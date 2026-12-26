The files in this directory are used to build the Gramps Windows AIO (All In One) installer.

# Build AIO for the master branch

1. Install MSYS2
    1. Download MSYS2 from <https://www.msys2.org/>.
    2. Install with the default options.
    3. From the Start menu, run "MSYS2 UCRT64".
    4. Upgrade system
     
        ```bash
        pacman -Syuu --noconfirm
        ```
        Run this command a second time, if the first run automatically closes MSYS2.

2. Install Git, if not already installed
    
    ```bash
    pacman -S git --noconfirm
    ```

3. Download Gramps sources from github :

    ```bash
    git clone https://github.com/gramps-project/gramps.git
    ```

4. Build AIO :

    ```bash
    cd gramps/aio
    ./build.sh
    ```
To capture the full output of the build, use `./build.sh >& build_log.txt`

The resulting AIO installer is in the directory `gramps/aio/ucrt64/src/GrampsAIO-[appversion]-[appbuild]_win64.exe`

The python virtual environment created during build (`c:\msys64\tmp\grampspythonenv\bin\python.exe` by default) can then be configured in Visual Studio Code and used to debug etc.

To delete the python virtual environment at the end of the build, call ```./build.sh true```. This can be useful when testing the build script.

# Run from source without building AIO

You don't need to build the installer to run or debug Gramps. These steps install only what Gramps needs to run, and create the same python virtual environment that `build.sh` creates, so the tips below work either way.

1. Install MSYS2 and Git, and download the Gramps sources, as in steps 1 to 3 above. Run the commands below in an "MSYS2 UCRT64" shell.

2. Install the prerequisites

    ```bash
    pacman -S --needed --noconfirm \
        intltool \
        mingw-w64-ucrt-x86_64-adwaita-icon-theme \
        mingw-w64-ucrt-x86_64-gtk3 \
        mingw-w64-ucrt-x86_64-librsvg \
        mingw-w64-ucrt-x86_64-python \
        mingw-w64-ucrt-x86_64-python-build \
        mingw-w64-ucrt-x86_64-python-cairo \
        mingw-w64-ucrt-x86_64-python-gobject \
        mingw-w64-ucrt-x86_64-python-pip
    ```

    These add optional features (maps, sorting, graphs, image metadata, spell checking):

    ```bash
    pacman -S --needed --noconfirm \
        mingw-w64-ucrt-x86_64-geocode-glib \
        mingw-w64-ucrt-x86_64-gexiv2 \
        mingw-w64-ucrt-x86_64-ghostscript \
        mingw-w64-ucrt-x86_64-graphviz \
        mingw-w64-ucrt-x86_64-gspell \
        mingw-w64-ucrt-x86_64-osm-gps-map \
        mingw-w64-ucrt-x86_64-python-icu \
        mingw-w64-ucrt-x86_64-python-pillow
    ```

3. Create the python virtual environment and install the pip packages

    ```bash
    python -m venv /tmp/grampspythonenv --system-site-packages
    source /tmp/grampspythonenv/bin/activate
    python -m pip install certifi requests
    ```
    Both are required, and are listed as dependencies in `pyproject.toml`:

    - `requests` is used for HTTP communication with FamilySearch (`gramps/gen/fs`).
    - `certifi` provides the CA certificate bundle used to verify those HTTPS connections.

    Gramps imports the FamilySearch code at startup, so it will not start if `certifi` or `requests` is missing.

    If `pyproject.toml` also lists `orjson`, that version of Gramps needs it to start. Install it too, along with `rust`, because pip may have to build `orjson` from source:

    ```bash
    pacman -S --needed --noconfirm mingw-w64-ucrt-x86_64-rust
    python -m pip install orjson
    ```

4. Build the resources (translations, icons and so on) into `build/share`. From the root of the Gramps source tree:

    ```bash
    python -m build --wheel
    ```
    Run it again after pulling changes to `po/` or `data/`.

5. Run Gramps

    ```bash
    python Gramps.py
    ```

6. Debug Gramps in Visual Studio Code

    Add a configuration like this to `.vscode/launch.json`. It runs the python from the virtual environment outside MSYS2, so the MSYS2 `bin` folders must be on its `PATH`. Adjust `C:\msys64` if MSYS2 is installed elsewhere.

    ```json
    {
        "name": "Gramps",
        "type": "debugpy",
        "request": "launch",
        "python": "C:\\msys64\\tmp\\grampspythonenv\\bin\\python.exe",
        "program": "${workspaceFolder}/Gramps.py",
        "cwd": "${workspaceFolder}",
        "console": "integratedTerminal",
        "env": {
            "GIO_USE_VFS": "local",
            "GRAMPS_RESOURCES": "${workspaceFolder}/build/share",
            "PATH": "C:\\msys64\\ucrt64\\bin;C:\\msys64\\usr\\bin;${env:PATH}"
        }
    }
    ```

# Useful Tips
Tips for developing Gramps on Windows with Visual Studio code.

All tips assume that you have built AIO, or followed "Run from source without building AIO". All commands should be run from the root directory of the Gramps source tree, unless stated otherwise.

1. Add an MSYS2 terminal option to Visual Studio Code

    This allows you to create an MSYS2 terminal within VSCode

    1. In Visual Studio Code, press Ctrl+Shift+P.
    2. Search for Preferences: Open Settings (JSON) and select it.
    3. Add the following text
        ```json
        "terminal.integrated.profiles.windows": {
            "MSYS2 UCRT64": {
                "path": "C:\\msys64\\usr\\bin\\bash.exe",
                "args": [
                    "--login",
                    "-i"
                ],
                "env": {
                    "MSYSTEM": "UCRT64",
                    "CHERE_INVOKING": "1"
                }
            }
        }
        ```
        Note: If the `terminal.integrated.profiles.windows` attribute already exists, you will need to manually merge the above entry.
2. Activate python
    
    Gramps requires several python packages to run. The easiest way to get the correct configuration is to reuse the python venv created when building AIO. To activate the python venv created during the AIO build process, run

    ```bash 
    source /tmp/grampspythonenv/bin/activate
    ```

    Tip: You can usually build AIO once and use this venv repeatedly. There is no need to build every time you change the code. This does not apply if you switch between gramps versions e.g. master to gramps60 or are changing gramps dependencies.
3. Run `mypy` locally
    1. Install mypy and types-requests: `python3 -m pip install mypy types-requests`
    2. Run mypy: `mypy`
4. Run `black` locally
    1. Install black to check all files: `python3 -m pip install black`
    2. Run black to _check_ files: `black . --check`
    3. Run black to _fix_ files: `black .`
5. Run unit tests locally
    1. Run all unit tests

        ```bash
        LANGUAGE= LANG=en_US.utf-8 GRAMPS_RESOURCES=build/share python -m unittest discover -p '*_test.py'
        ```
    2. Run an individual unit test

        In this example, only the `gramps.plugins.test.reports_test.TestDynamic` tests are run

        ```bash
        LANGUAGE= LANG=en_US.utf-8 GRAMPS_RESOURCES=build/share python -m unittest gramps.plugins.test.reports_test.TestDynamic
        ```
    
    Note: a small number of unit tests are skipped when run on Windows

