"""Write THIRD-PARTY-NOTICES.txt from backend/magpie/about.py (the one list of components).

    .venv\\Scripts\\python.exe scripts\\write_notices.py

test_app_data_about.py fails if the committed file and about.py disagree, so rerun this after
changing NOTICES (e.g. a new dependency).
"""
from magpie import about

about.NOTICES_FILE.write_text(about.notices_text(), encoding="utf-8", newline="\r\n")
print(f"Wrote {about.NOTICES_FILE}")
