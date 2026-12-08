"""MODULE_CONTRACT: __main__.py
PURPOSE: `python -m newsagg` entry point; calls cli.main. The desktop shortcut runs it through pythonw.
LINKS: cli.main, scripts/create_shortcut.ps1
KEYWORDS: entry point, __main__ guard, multiprocessing spawn, pythonw, shortcut
"""

from newsagg.cli import main

# RATIONALE: the guard is required: the native NiceGUI window starts in a child process
# (multiprocessing spawn), which imports this module again and must not run main() a second time
if __name__ == "__main__":
    main()
