# Numbers only: primary screen bounds, system DPI and every PBIDesktop main
# window's rect, maximized state and DPI. No screenshots, titles or paths.
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Add-Type -AssemblyName System.Windows.Forms
Add-Type @'
using System;
using System.Runtime.InteropServices;
public static class VqsGeom {
  [StructLayout(LayoutKind.Sequential)] public struct RECT { public int L, T, R, B; }
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
  [DllImport("user32.dll")] public static extern bool IsZoomed(IntPtr h);
  [DllImport("user32.dll")] public static extern uint GetDpiForWindow(IntPtr h);
  [DllImport("user32.dll")] public static extern uint GetDpiForSystem();
}
'@
$screen = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds
$windows = @(Get-Process PBIDesktop -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne 0 } | ForEach-Object {
  $r = New-Object VqsGeom+RECT
  [void][VqsGeom]::GetWindowRect($_.MainWindowHandle, [ref]$r)
  @{ rect = @($r.L, $r.T, ($r.R - $r.L), ($r.B - $r.T)); maximized = [VqsGeom]::IsZoomed($_.MainWindowHandle);
     dpi = [VqsGeom]::GetDpiForWindow($_.MainWindowHandle) }
})
@{ screen = @($screen.Width, $screen.Height); system_dpi = [VqsGeom]::GetDpiForSystem(); windows = $windows } |
  ConvertTo-Json -Depth 4 -Compress
