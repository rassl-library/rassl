# Installs the RASSL library system on a Windows computer and puts one icon on the desktop.
# Run in PowerShell:  irm https://raw.githubusercontent.com/iamarasinghe96/rassl/main/install.ps1 | iex
# Safe to run again: it repairs the installation and never touches the data folder.
& {
    $ErrorActionPreference = 'Stop'
    $repo = 'https://github.com/iamarasinghe96/rassl.git'
    $folder = 'C:\RASSL'

    function Update-Path {
        $env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')
    }
    function Install-Tool($command, $id, $name, $site) {
        if (Get-Command $command -ErrorAction SilentlyContinue) { return }
        Write-Host "Installing $name"
        if (Get-Command winget -ErrorAction SilentlyContinue) {
            winget install --id $id -e --source winget --accept-package-agreements --accept-source-agreements | Out-Host
            Update-Path
        }
        if (-not (Get-Command $command -ErrorAction SilentlyContinue)) {
            throw "$name could not be installed. Install it from $site, open a new PowerShell window and run this again."
        }
    }

    try {
        Install-Tool 'git' 'Git.Git' 'Git' 'https://git-scm.com/download/win'
        Install-Tool 'py' 'Python.Python.3.12' 'Python' 'https://www.python.org/downloads/'

        if (Test-Path "$folder\.git") {
            Write-Host "$folder is already installed. Repairing it."
        } elseif (Test-Path $folder) {
            throw "$folder already exists but was not made by this installer. Rename it, run this again, then copy its data folder into the new $folder."
        } else {
            git clone --branch main $repo $folder
            if ($LASTEXITCODE -ne 0) { throw 'The download from GitHub failed. Check the internet connection and run this again.' }
        }

        & "$folder\setup.bat" quiet
        if ($LASTEXITCODE -ne 0) { throw 'Setup did not finish. Read the message above, then run this again.' }

        $link = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path ([Environment]::GetFolderPath('Desktop')) 'RASSL Library.lnk'))
        $link.TargetPath = "$folder\start.bat"
        $link.WorkingDirectory = $folder
        $link.IconLocation = "$folder\library\static\icon.ico"
        $link.Description = 'Update and open the library system'
        $link.Save()
        Write-Host "`nFinished. Double-click 'RASSL Library' on the desktop." -ForegroundColor Green
    } catch {
        Write-Host "`n$($_.Exception.Message)" -ForegroundColor Red
    }
}
