@echo off
set SCRIPT_DIR=%~dp0
python "%SCRIPT_DIR%components\evennia_llm_stack\install_llm_stack.py" %*
