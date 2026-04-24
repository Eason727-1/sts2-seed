Set WshShell = CreateObject("WScript.Shell")
scriptDir = CreateObject("Scripting.FileSystemObject").GetParentFolderName(WScript.ScriptFullName)
batPath = scriptDir & "\\STS2 Roll Tool GUI.bat"
WshShell.Run """" & batPath & """", 0, False
