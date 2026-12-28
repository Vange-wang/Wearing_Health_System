param([Parameter(Mandatory)][string]$Sdk,[switch]$Configure)
$ErrorActionPreference='Stop'
$Sdk=(Resolve-Path -LiteralPath $Sdk).Path
$env:PYTHONUTF8='1'
$env:PYTHONDONTWRITEBYTECODE='1'
$env:IDF_TOOLS_PATH='D:\esp-idf-tools'
$env:IDF_PATH="$env:IDF_TOOLS_PATH\frameworks\esp-idf-v5.2.7"
$env:IDF_PYTHON_ENV_PATH="$env:IDF_TOOLS_PATH\python_env\idf5.2_py3.11_env"
$env:IDF_COMPONENT_MANAGER='0'
$env:IDF_CCACHE_ENABLE='0'
$env:Path="$env:IDF_PYTHON_ENV_PATH\Scripts;$env:Path"
$env:TEMP=$env:TMP=(New-Item -Force -ItemType Directory "$Sdk/tmp").FullName
Set-Location -LiteralPath $Sdk
foreach($name in 'components','spiffs','CMakeLists.txt','dependencies.lock','partitions.csv','sdkconfig','sdkconfig.defaults'){
    if(!(Test-Path -LiteralPath $name)){throw "Missing SDK input: $name"}
}
$dirs=foreach($glob in 'cmake/*/bin/cmake.exe','ninja/*/ninja.exe','xtensa-esp-elf/*/*/bin/xtensa-esp32s3-elf-gcc.exe','esp32ulp-elf/*/*/bin/esp32ulp-elf-as.exe'){(Get-Item "$env:IDF_TOOLS_PATH/tools/$glob").DirectoryName}
$env:PATH=($dirs -join ';')+';'+$env:PATH
$env:ESP_ROM_ELF_DIR=(Get-ChildItem "$env:IDF_TOOLS_PATH/tools/esp-rom-elfs" -Directory | Select-Object -First 1).FullName
if(Test-Path 'R:\'){throw 'build drive occupied'}
subst.exe R: $Sdk
if($LASTEXITCODE){exit 1}
try {
  Push-Location R:\
  if($Configure -or !(Test-Path build/build.ninja)){
  cmake -S . -B build -G Ninja -DIDF_TARGET=esp32s3 -DPYTHON="$env:IDF_PYTHON_ENV_PATH/Scripts/python.exe" -DVOICE_WAKE_DIAGNOSTICS=ON -DVOICE_V2_FAILURE_DIAGNOSTICS=ON -DCMAKE_EXPORT_COMPILE_COMMANDS=ON
  if($LASTEXITCODE){throw 'configure failed'}
  }
  ninja -C build -j 3 app
  if($LASTEXITCODE){throw 'app build failed'}
} finally {
  Pop-Location
  subst.exe R: /D
}
