@echo off
rem Puts the one library the toolbox needs (shapely) into the "lib" folder beside it.
rem Uses ArcGIS Pro's own Python and changes nothing in ArcGIS Pro.
setlocal
set "PY=%ProgramFiles%\ArcGIS\Pro\bin\Python\envs\arcgispro-py3\python.exe"
if not exist "%PY%" set "PY=%LocalAppData%\Programs\ArcGIS\Pro\bin\Python\envs\arcgispro-py3\python.exe"
if not exist "%PY%" (
  echo ArcGIS Pro was not found on this computer.
  goto failed
)
set "PYTHONPATH=%~dp0lib"
"%PY%" -c "import shapely" >nul 2>nul
if not errorlevel 1 goto done
echo Setting up. This takes less than a minute...
"%PY%" -m pip install --quiet --disable-pip-version-check --no-deps --only-binary :all: --upgrade --target "%~dp0lib" shapely
if errorlevel 1 (
  echo Setup failed. Check your internet connection, close ArcGIS Pro, and try again.
  goto failed
)
"%PY%" -c "import shapely"
if errorlevel 1 (
  echo The library was installed but will not load. Move this folder somewhere with a shorter path and try again.
  goto failed
)
:done
echo Ready. In ArcGIS Pro, add Geolineage.pyt from the Catalog pane.
if not "%~1"=="/q" pause
exit /b 0
:failed
if not "%~1"=="/q" pause
exit /b 1
