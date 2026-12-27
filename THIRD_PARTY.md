# Third-party libraries

None of these are bundled in this repository; `pip` installs them from `requirements.txt`.
Versions and licences were read from the installed package metadata (`importlib.metadata`) of the environment
used for the test run, on Python 3.13.5.

| Package | Version tested | Licence as declared in the package metadata |
|---|---|---|
| PySide6-Essentials | 6.12.0 | LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only |
| shiboken6 (dependency of PySide6) | 6.12.0 | LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only |
| pandas | 3.1.1 | BSD-3-Clause |
| numpy | 2.5.4 | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 |
| scipy | 1.18.1 | BSD License (classifier) |
| matplotlib | 3.11.2 | Python Software Foundation License (classifier); "License agreement for matplotlib versions 1.3.0 and later" |
| pywin32 | 312 | PSF |
| pytest (tests only) | 9.2.0 | MIT |

PySide6 is offered under a choice of licences that includes the LGPL-3.0.

OriginLab Origin is commercial software. It is not included, and is needed only for the `.opju` export.
