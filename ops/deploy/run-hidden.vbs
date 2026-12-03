' run-hidden.vbs - start a console program with no visible window, and wait for it.
'
' Why this exists: Task Scheduler runs an "interactive" task (LogonType=InteractiveToken)
' inside the logged-on user session. When the task action is a console program
' (powershell.exe / cmd.exe / python.exe), Windows creates a real console window on the
' desktop. Task Scheduler's own "Hidden" setting only hides the task in the UI - it does
' NOT hide that console window (measured 2026-12-03: Hidden=true still produced a visible
' window with a non-zero MainWindowHandle).
'
' The repo's older tasks already use this trick through <name>_hidden.vbs wrappers
' (nginx_monitor_hidden.vbs, start_ensure_hidden.vbs, ...). This is the shared version so
' new tasks do not need to copy the wrapper again.
'
' Usage (task action):
'   wscript.exe "D:\02_olbr_portal\ops\deploy\run-hidden.vbs" "C:\...\powershell.exe" -NoProfile -File "...\x.ps1"
' Arguments are re-quoted here, so paths with spaces survive.
' Window style 0 = hidden; bWaitOnReturn = True keeps the task in Running state while the
' child lives (that is what the smoke watcher's "restart on failure" relies on).
' The child's exit code becomes the task's LastTaskResult.
Option Explicit

Dim args, i, a, cmd, rc
If WScript.Arguments.Count < 1 Then
    WScript.Echo "usage: wscript.exe run-hidden.vbs <exe> [args...]"
    WScript.Quit 2
End If

cmd = ""
For i = 0 To WScript.Arguments.Count - 1
    a = WScript.Arguments(i)
    If InStr(a, " ") > 0 Then a = """" & a & """"
    cmd = cmd & a & " "
Next

rc = CreateObject("WScript.Shell").Run(Trim(cmd), 0, True)
WScript.Quit rc
