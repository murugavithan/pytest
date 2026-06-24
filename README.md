# DWG to PDF Converter - Required Installations

To run or deploy this application, you must install the following software applications and libraries on your server or container:

---

## 1. System Applications (Required)

### **ODA File Converter**
*   **Purpose**: The application requires **ODA File Converter** to translate the uploaded proprietary AutoCAD `.dwg` files to readable `.dxf` formats.
*   **Installation**:
    *   **Windows**: Download and install the installer from [Open Design Alliance](https://www.opendesign.com/guestfiles/oda_file_converter). Default installation directory is:
        `C:\Program Files\ODA\ODAFileConverter <version>\ODAFileConverter.exe`
    *   **Linux / Docker Containers**: Download and install the `.deb` package (for Debian/Ubuntu) from the Open Design Alliance site.
        Example installation command:
        ```bash
        dpkg -i ODAFileConverter_QT5_lnxX64_8.3.1_27.10.deb || apt-get install -f -y
        ```

### **System Library Dependencies (Linux/Docker Only)**
If deploying to a Linux server or inside a Docker container, ODA File Converter requires the following graphics and system libraries to run headless:
*   `libgl1-mesa-glx` (OpenGL Support)
*   `libglib2.0-0` (Glib Support)
*   `libxi6`
*   `libxrender1`
*   `libxrandr2`
*   `libxcursor1`
*   `libxinerama1`
*   `libxkbcommon0`
*   `libfontconfig1`

Install them via:
```bash
apt-get update && apt-get install -y \
    libgl1-mesa-glx \
    libglib2.0-0 \
    libxi6 \
    libxrender1 \
    libxrandr2 \
    libxcursor1 \
    libxinerama1 \
    libxkbcommon0 \
    libfontconfig1
```

---

## 2. Python Environment & Libraries (Required)

Ensure you have **Python 3.8+** installed along with the following libraries:

1.  **`flask`** - Web framework routing the frontend UI and endpoint API.
2.  **`ezdxf`** - Python CAD library parsing DXF structures.
3.  **`pymupdf` (Highly Recommended)** - High-speed PDF rendering and size optimization backend.
4.  **`matplotlib`** - Render fallback engine if `pymupdf` is not installed.
5.  **`python-dotenv`** - Environment variable loader configuration.

Install all Python dependencies via:
```bash
pip install -r requirements.txt
```
