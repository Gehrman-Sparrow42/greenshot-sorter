' Run the sorter hidden and restart it if it crashes.
' Exit code 0 is a normal stop; 2 means another watcher already owns the inbox.
Set FSO = CreateObject("Scripting.FileSystemObject")
ScriptDir = FSO.GetParentFolderName(WScript.ScriptFullName)
ParentDir = FSO.GetParentFolderName(ScriptDir)
Set WshShell = CreateObject("WScript.Shell")

PythonExe = ParentDir & "\.venv\Scripts\python.exe"
If Not FSO.FileExists(PythonExe) Then
    PythonExe = ScriptDir & "\.venv\Scripts\python.exe"
End If

SorterPy = ScriptDir & "\sorter.py"
Command = chr(34) & PythonExe & chr(34) & " " & chr(34) & SorterPy & chr(34)
Do
    ExitCode = WshShell.Run(Command, 0, True)
    If ExitCode = 0 Or ExitCode = 2 Then Exit Do
    WScript.Sleep 15000
Loop
Set WshShell = Nothing
Set FSO = Nothing
