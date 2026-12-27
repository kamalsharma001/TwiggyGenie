"""Validate and import the official dataset. Repeatable and all-or-nothing.

  python scripts/import_official.py --check     validate and write the report only
  python scripts/import_official.py             also import into DATABASE_URL

adapt() is the older generic field-renaming helper, kept for its tests."""
import csv,json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]

def load(path):
    p=Path(path); text=p.read_text(encoding="utf-8-sig")
    return list(csv.DictReader(text.splitlines(keepends=True))) if p.suffix.lower()==".csv" else json.loads(text)
def adapt(rows,mapping,required=("id",)):
    good,bad=[],[]
    for n,row in enumerate(rows):
        rec={k:row.get(v) for k,v in mapping.items()}
        missing=[k for k in required if rec.get(k) in (None,"")]
        if missing: bad.append({"row":n,"missing":missing,"raw":row})
        else: good.append({**rec,"source_payload":row})
    return good,bad

def main(argv: list[str]) -> int:
    sys.path.insert(0, str(ROOT / "backend"))
    from sqlalchemy.orm import Session

    from app.core.config import get_settings
    from app.db import official
    from app.db.seed import seed
    from app.db.session import get_engine

    folder = ROOT / "data" / "official"
    restaurants, dishes = official.read(folder)
    report = {"errors": official.validate(restaurants, dishes), "import": None}
    if not report["errors"]:
        report["dataset"] = official.statistics(folder, restaurants, dishes)
        if "--check" not in argv:
            url = get_settings().database_url
            if url is None:
                raise SystemExit("DATABASE_URL is not set")
            with Session(get_engine(url.get_secret_value())) as session:
                result = seed(session, official.convert(restaurants, dishes), "official")
                if result["failures"]:
                    session.rollback()
                    report["errors"] = [f"{f['id']}: {f['reason']}" for f in result["failures"][:50]]
                else:
                    session.commit()
                    report["import"] = {k: result[k] for k in ("restaurants", "dishes")}
    (ROOT / "reports").mkdir(exist_ok=True)
    (ROOT / "reports" / "official_validation_report.json").write_text(json.dumps(report, indent=1) + "\n",
                                                                     encoding="utf-8")
    print(json.dumps({"errors": len(report["errors"]), "import": report["import"]}))
    return 1 if report["errors"] else 0

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
