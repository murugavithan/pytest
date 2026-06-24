import os
import tempfile
import subprocess
import logging
import traceback
import uuid
import threading
import time
import shutil
from flask import Flask, request, jsonify, make_response, send_file, render_template
from werkzeug.utils import secure_filename
from dotenv import load_dotenv

# Setup Matplotlib to use headless backend and optimize drawing speed
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import matplotlib.style as mplstyle
mplstyle.use('fast')

# Enable path simplification for faster CAD drawings rendering
matplotlib.rcParams['path.simplify'] = True
matplotlib.rcParams['path.simplify_threshold'] = 0.1

import ezdxf
from ezdxf.addons.drawing import RenderContext, Frontend
from ezdxf.addons.drawing.matplotlib import MatplotlibBackend

# Load environment variables (like ODA_PATH) from .env if present
load_dotenv()

app = Flask(__name__)
# 100 MB max length
app.config['MAX_CONTENT_LENGTH'] = 100 * 1024 * 1024

# Global tasks tracking dictionary: task_id -> task_data
tasks = {}
tasks_lock = threading.Lock()

ODA_PATH = os.environ.get("ODA_PATH", r"C:\Program Files\ODA\ODAFileConverter 27.1.0\ODAFileConverter.exe")

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(name)s: %(message)s',
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler("converter.log", encoding="utf-8")
    ]
)
logger = logging.getLogger("dwg_to_pdf")

# Background cleaner thread to purge old task directories and data
def cleanup_worker():
    while True:
        time.sleep(300)  # Run every 5 minutes
        now = time.time()
        with tasks_lock:
            for task_id, task in list(tasks.items()):
                # Clean up tasks older than 30 minutes
                if now - task["start_time"] > 1800:
                    logger.info(f"Cleaning up expired task {task_id} (started at {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(task['start_time']))})")
                    try:
                        temp_dir = task.get("temp_dir")
                        if temp_dir and os.path.exists(temp_dir):
                            shutil.rmtree(temp_dir)
                            logger.info(f"Removed temp directory for task {task_id}")
                    except Exception as ce:
                        logger.error(f"Error purging temp files for task {task_id}: {str(ce)}")
                    tasks.pop(task_id, None)

# Start cleanup thread
threading.Thread(target=cleanup_worker, daemon=True).start()
# UI Template is located in templates/index.html

# Background thread function to process CAD conversion
def background_conversion(task_id, filename, dwg_temp_path, bg_option, exclude_hatches):
    logger.info(f"[{task_id}] Background conversion thread started for '{filename}'")
    temp_dir = os.path.dirname(dwg_temp_path)
    
    try:
        # Create unique nested directory for output to feed ODA Converter
        in_dir = os.path.join(temp_dir, "in")
        out_dir = os.path.join(temp_dir, "out")
        os.makedirs(in_dir, exist_ok=True)
        os.makedirs(out_dir, exist_ok=True)
        
        # Move temporary file to input directory
        final_dwg_path = os.path.join(in_dir, filename)
        shutil.move(dwg_temp_path, final_dwg_path)
        
        # Update progress
        with tasks_lock:
            if task_id in tasks:
                tasks[task_id]["progress"] = "Converting DWG to DXF via ODA File Converter..."
        
        logger.info(f"[{task_id}] Running ODA File Converter on '{final_dwg_path}'...")
        # Step 1: DWG to DXF via ODA File Converter
        result = subprocess.run([
            ODA_PATH,
            in_dir,
            out_dir,
            "ACAD2018",
            "DXF",
            "0",
            "1"
        ], check=True, capture_output=True, text=True)
        logger.info(f"[{task_id}] ODA File Converter completed.")
        if result.stdout:
            logger.info(f"[{task_id}] ODA Converter stdout:\n{result.stdout}")
            
        # Find the resulting DXF file
        dxf_files = [f for f in os.listdir(out_dir) if f.lower().endswith('.dxf')]
        if not dxf_files:
            raise Exception("No DXF file found in output directory after ODA conversion.")
            
        dxf_path = os.path.join(out_dir, dxf_files[0])
        pdf_filename = filename.rsplit('.', 1)[0] + ".pdf"
        pdf_path = os.path.join(temp_dir, pdf_filename)
        logger.info(f"[{task_id}] DXF path: '{dxf_path}'")
        
        # Update progress
        with tasks_lock:
            if task_id in tasks:
                tasks[task_id]["progress"] = "Parsing DXF file structure..."
                
        # Step 2: DXF to PDF via ezdxf (PyMuPDF if available, else Matplotlib)
        doc = ezdxf.readfile(dxf_path)
        msp = doc.modelspace()
        
        # Delete infinite construction lines (RAY and XLINE) which break bounding box calculation
        infinite_types = ['RAY', 'XLINE']
        for inf_type in infinite_types:
            inf_entities = list(msp.query(inf_type))
            if inf_entities:
                logger.info(f"[{task_id}] Removing {len(inf_entities)} infinite {inf_type} entities to fix bounding box limits.")
                for entity in inf_entities:
                    try:
                        msp.delete_entity(entity)
                    except Exception as de:
                        logger.warning(f"[{task_id}] Could not delete {inf_type} entity: {str(de)}")
        
        # Delete all HATCH entities if optimization is enabled
        if exclude_hatches:
            logger.info(f"[{task_id}] Excluding HATCH entities from rendering to speed up process.")
            hatches = list(msp.query('HATCH'))
            logger.info(f"[{task_id}] Removing {len(hatches)} HATCH entities.")
            for hatch in hatches:
                try:
                    msp.delete_entity(hatch)
                except Exception as de:
                    logger.warning(f"[{task_id}] Could not delete hatch entity: {str(de)}")
        
        # Check if PyMuPDF backend is available for fast rendering
        try:
            from ezdxf.addons.drawing import pymupdf
            from ezdxf.addons.drawing import layout
            from ezdxf.addons.drawing.config import Configuration, BackgroundPolicy, ColorPolicy
            import fitz  # Verify PyMuPDF package is installed
            use_pymupdf = True
        except ImportError:
            use_pymupdf = False
            logger.warning(f"[{task_id}] PyMuPDF (fitz) is not installed. Falling back to Matplotlib, which is MUCH slower. Run 'pip install pymupdf' to speed up drawing.")

        with tasks_lock:
            if task_id in tasks:
                tasks[task_id]["progress"] = "Rendering CAD lines to PDF..."

        if use_pymupdf:
            logger.info(f"[{task_id}] Using PyMuPDF backend for fast rendering...")
            backend = pymupdf.PyMuPdfBackend()
            ctx = RenderContext(doc)
            
            # Configure colors, background policy, and drawing approximations for speed
            # circle_approximation_count=32 (reduces circle segments from 128)
            # max_flattening_distance=0.1 (reduces spline segments for text glyphs)
            if bg_option == 'dark':
                config = Configuration(
                    background_policy=BackgroundPolicy.CUSTOM,
                    custom_bg_color="#121212",
                    color_policy=ColorPolicy.COLOR,
                    circle_approximation_count=32,
                    max_flattening_distance=0.1
                )
            else:
                config = Configuration(
                    background_policy=BackgroundPolicy.WHITE,
                    color_policy=ColorPolicy.COLOR,
                    circle_approximation_count=32,
                    max_flattening_distance=0.1
                )
            
            Frontend(ctx, backend, config=config).draw_layout(msp)
            pdf_data_bytes = backend.get_pdf_bytes(layout.Page(0, 0))
            
            # Optimize and compress the PDF using PyMuPDF (fitz)
            try:
                logger.info(f"[{task_id}] Compressing PDF using PyMuPDF...")
                pdf_doc = fitz.open(stream=pdf_data_bytes, filetype="pdf")
                # garbage=4: remove duplicate objects and unused resources
                # deflate=True: compress streams
                compressed_bytes = pdf_doc.write(garbage=4, deflate=True)
                logger.info(f"[{task_id}] Compressed PDF from {len(pdf_data_bytes)} bytes to {len(compressed_bytes)} bytes.")
                pdf_data_bytes = compressed_bytes
            except Exception as ex:
                logger.warning(f"[{task_id}] Failed to compress PDF: {str(ex)}")
                
            with open(pdf_path, 'wb') as fp:
                fp.write(pdf_data_bytes)
            logger.info(f"[{task_id}] PyMuPDF PDF rendering and compression complete.")
        else:
            logger.info(f"[{task_id}] Using Matplotlib backend...")
            from ezdxf.addons.drawing.matplotlib import qsave
            if bg_option == 'dark':
                qsave(msp, pdf_path, bg="#121212", fg="#ffffff")
            else:
                qsave(msp, pdf_path, bg="#ffffff", fg="#000000")
            logger.info(f"[{task_id}] Matplotlib PDF rendering complete.")
            
        # Verify the PDF exists and is populated
        if not os.path.exists(pdf_path) or os.path.getsize(pdf_path) == 0:
            raise Exception("Generated PDF file is empty or missing.")
            
        with tasks_lock:
            if task_id in tasks:
                tasks[task_id]["status"] = "completed"
                tasks[task_id]["progress"] = "Conversion successful."
                tasks[task_id]["pdf_path"] = pdf_path
                tasks[task_id]["pdf_filename"] = pdf_filename
        logger.info(f"[{task_id}] Task completed successfully. PDF saved at: '{pdf_path}'")
        
    except Exception as e:
        logger.error(f"[{task_id}] Conversion failed with error:\n{traceback.format_exc()}")
        with tasks_lock:
            if task_id in tasks:
                tasks[task_id]["status"] = "failed"
                tasks[task_id]["error"] = str(e)
                tasks[task_id]["progress"] = "Failed to convert file."

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/convert', methods=['POST'])
def convert():
    if 'file' not in request.files:
        return "No file uploaded", 400
    
    file = request.files['file']
    if file.filename == '':
        return "No selected file", 400
        
    if not file.filename.lower().endswith('.dwg'):
        return "Invalid file type. Please upload a .dwg file.", 400

    if not os.path.exists(ODA_PATH):
        logger.error(f"ODA_PATH not found: {ODA_PATH}")
        return "Server configuration error: ODA File Converter not found.", 500

    bg_option = request.form.get('bg_color', 'light')
    exclude_hatches = request.form.get('exclude_hatches', 'true') == 'true'
    
    filename = secure_filename(file.filename)
    task_id = str(uuid.uuid4())
    
    # Create temporary space for holding raw uploads before processing
    # Persistent temp dir for this specific task; we will clean it up in cleanup_worker or on download
    task_temp_dir = tempfile.mkdtemp()
    dwg_temp_path = os.path.join(task_temp_dir, filename)
    file.save(dwg_temp_path)
    
    # Store initial state in global tasks tracker
    with tasks_lock:
        tasks[task_id] = {
            "status": "processing",
            "progress": "Task queued.",
            "start_time": time.time(),
            "filename": filename,
            "temp_dir": task_temp_dir
        }
        
    logger.info(f"Initiated task {task_id} for DWG conversion of '{filename}'. Background thread launching...")
    
    # Spin up background thread to handle conversion asynchronously
    thread = threading.Thread(
        target=background_conversion,
        args=(task_id, filename, dwg_temp_path, bg_option, exclude_hatches),
        daemon=True
    )
    thread.start()
    
    return jsonify({"task_id": task_id, "status": "processing"})

@app.route('/status/<task_id>', methods=['GET'])
def get_status(task_id):
    with tasks_lock:
        task = tasks.get(task_id)
        
    if not task:
        return "Task not found", 404
        
    elapsed = time.time() - task["start_time"]
    
    response_data = {
        "status": task["status"],
        "progress": task["progress"],
        "elapsed": elapsed
    }
    
    if task["status"] == "failed":
        response_data["error"] = task.get("error", "Unknown error occurred.")
        
    return jsonify(response_data)

@app.route('/download/<task_id>', methods=['GET'])
def download(task_id):
    with tasks_lock:
        task = tasks.get(task_id)
        
    if not task:
        return "Task not found or expired.", 404
        
    if task["status"] != "completed":
        return f"Task is not completed. Current status: {task['status']}", 400
        
    pdf_path = task.get("pdf_path")
    pdf_filename = task.get("pdf_filename")
    
    if not pdf_path or not os.path.exists(pdf_path):
        return "Generated PDF could not be found on the server.", 404
        
    # Serve the file
    response = send_file(
        pdf_path,
        as_attachment=True,
        download_name=pdf_filename,
        mimetype='application/pdf'
    )
    
    # We clean up the task files from disk shortly after serving.
    # We offload deletion to a quick background timer to make sure send_file handles the read first.
    def delayed_cleanup(directory_path, tid):
        time.sleep(10) # Wait 10 seconds for transfer to complete
        logger.info(f"Delayed cleanup running for completed task {tid}")
        try:
            if os.path.exists(directory_path):
                shutil.rmtree(directory_path)
                logger.info(f"Purged task files from directory: '{directory_path}'")
        except Exception as e:
            logger.error(f"Error during delayed cleanup for task {tid}: {str(e)}")
            
        with tasks_lock:
            tasks.pop(tid, None)
            
    threading.Thread(
        target=delayed_cleanup,
        args=(task.get("temp_dir"), task_id),
        daemon=True
    ).start()
    
    return response

if __name__ == '__main__':
    debug_mode = os.environ.get("FLASK_DEBUG", "True").lower() in ("true", "1", "t")
    port = int(os.environ.get("PORT", 5000))
    app.run(debug=debug_mode, port=port)

