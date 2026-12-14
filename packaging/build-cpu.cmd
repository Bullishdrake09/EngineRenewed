@echo off
setlocal
cd /d "%~dp0.."
set "TEMP=%CD%\work"
set "TMP=%TEMP%"
if not exist cpu\bin mkdir cpu\bin
call "C:\Program Files\Microsoft Visual Studio\18\Community\VC\Auxiliary\Build\vcvars64.bat" >nul || exit /b 1
set flags=/nologo /EHsc /std:c++17 /O2 /openmp /fp:precise /MT /utf-8 /bigobj
cl %flags% /arch:AVX2 cpu\main.cpp /Fowork\fast.obj /Fecpu\bin\renewed-fast.exe || exit /b 1
cl %flags% cpu\main.cpp /Fowork\base.obj /Fecpu\bin\renewed.exe || exit /b 1
copy /y "%VCToolsRedistDir%x64\Microsoft.VC145.OpenMP\vcomp140.dll" cpu\bin\vcomp140.dll
