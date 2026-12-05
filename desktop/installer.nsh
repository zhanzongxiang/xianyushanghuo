!macro customInstall
  # Per-user updates can restart directly without relying on an Explorer shortcut.
  ${if} ${isForceRun}
  ${andIf} ${Silent}
    Exec '"$INSTDIR\${APP_EXECUTABLE_FILENAME}" --updated'
    !insertmacro quitSuccess
  ${endIf}
!macroend
