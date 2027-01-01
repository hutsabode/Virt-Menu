# Runs on GitHub's Windows machines: the test, and pictures of the screen
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
function Picture($name) {
  $b = [System.Windows.Forms.SystemInformation]::VirtualScreen; $p = New-Object System.Drawing.Bitmap $b.Width, $b.Height
  [System.Drawing.Graphics]::FromImage($p).CopyFromScreen($b.Location, [System.Drawing.Point]::Empty, $b.Size); $p.Save("$PWD\$name.png")
  $m = New-Object System.IO.MemoryStream; $p.Save($m, [System.Drawing.Imaging.ImageFormat]::Jpeg); "PICTURE $name " + [Convert]::ToBase64String($m.ToArray())
}
Set-Location "$PSScriptRoot\..\dist"
Get-CimInstance Win32_OperatingSystem | ForEach-Object { "$($_.Caption) $($_.BuildNumber)" }
"explorer: $((Get-Process explorer -ErrorAction SilentlyContinue).Count)"
& .\test.exe "$PWD\Depth Gadget.exe"; $bad = $LASTEXITCODE
Picture windows
Start-Process ".\Depth Gadget.exe"; Start-Sleep 2; Picture settings
exit $bad
