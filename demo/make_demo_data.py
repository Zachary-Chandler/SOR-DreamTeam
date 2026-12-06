"""Generate a FAKE registry export and a FAKE removal notice for trying the pipeline.

Usage:
    python3 demo/make_demo_data.py [output_dir] [--people N]

Writes, into output_dir (default: data/demo, which is gitignored):
    DEMO-FAKE_DATA.zip           same layout as the DPS export zip (tab-delimited .txt files
                                 plus SqlBcpFormatFiles/*.xml), so load_registry_pg.py reads
                                 it exactly like the real thing
    demo_removal_notice.txt      a removal email body listing 3 of the fake people, for
                                 trying apply_removals.py

Every name, date and number is made up (fixed random seed, so the output is the same each
run). DPS numbers are in the 99xxxxxx range. No photo rows are generated, so the dashboard
never tries to load a real person's photo from DPS for a fake DPS number.

Standard library only; Python 3.8+.
"""
import argparse
import io
import random
import zipfile
from datetime import date, timedelta
from pathlib import Path

ROOT = "DEMO-FAKE_DATA"
SEED = 20261205

# Clearly fictional surnames so nobody mistakes demo rows for real registrants.
SURNAMES = ["SAMPLE", "EXAMPLE", "TESTCASE", "PLACEHOLDER", "MOCKWELL", "DEMOSON",
            "FICTIONAL", "DUMMYFIELD", "PROTOTYPE", "SANDBOX", "FIXTURE", "STUBBS"]
FIRST_M = ["ALEX", "BRIAN", "CARLOS", "DEREK", "ETHAN", "FRANK", "GARY", "HECTOR", "IVAN", "JAMES"]
FIRST_F = ["ANNA", "BETH", "CARLA", "DIANA", "ELENA"]
STREETS = ["DEMO ST", "SAMPLE AVE", "EXAMPLE BLVD", "TEST RD", "PLACEHOLDER LN"]
CITIES = [("DENTON", "121", "76201"), ("AUSTIN", "227", "78701"), ("DALLAS", "057", "75201"),
          ("HOUSTON", "101", "77002"), ("EL PASO", "071", "79901")]
OFFENSES = [  # (OFF_COD, LEN_TXT, CIT_TXT) - fictional descriptions
    ("DEMO01", "DEMO OFFENSE TYPE A", "DEMO PC 1.01"),
    ("DEMO02", "DEMO OFFENSE TYPE B", "DEMO PC 1.02"),
    ("DEMO03", "DEMO OFFENSE TYPE C", "DEMO PC 1.03"),
    ("DEMO04", "DEMO OFFENSE TYPE D", "DEMO PC 1.04"),
]

# (table, [(column, SQL Server bcp type)]) - the columns load_registry_pg.py and
# transform_to_cleaned.py use, with the types the real export declares.
I, C, D, F = "SQLINT", "SQLVARYCHAR", "SQLDATETIME", "SQLFLT8"
LAYOUT = {
    "INDV": [("IND_IDN", I), ("DPS_NBR", C)],
    "PERSON": [("IND_IDN", I), ("PER_IDN", I), ("SEX_COD", C), ("RAC_COD", C), ("HGT_QTY", "SQLSMALLINT"),
               ("WGT_QTY", "SQLSMALLINT"), ("HAI_COD", C), ("EYE_COD", C), ("ETH_COD", C)],
    "NAME": [("NAM_IDN", I), ("PER_IDN", I), ("TYP_COD", C), ("NAM_TXT", C), ("LNA_TXT", C), ("FNA_TXT", C)],
    "BRTHDATE": [("DOB_IDN", I), ("PER_IDN", I), ("TYP_COD", C), ("DOB_DTE", D)],
    "INDV_SOR": [("IND_IDN", I), ("DPS_NBR", C), ("RSK_COD", C), ("SSZ_COD", C), ("SWD_COD", C),
                 ("ERT_COD", C), ("ERD_DTE", D), ("VRP_COD", C)],
    "Photo": [("IND_IDN", I), ("PhotoId", I), ("POS_DTE", D)],
    "Offense": [("IND_IDN", I), ("OffenseId", I), ("COO_COD", C), ("COJ_COD", C), ("JOO_COD", C),
                ("OFF_COD", C), ("VER_NBR", I), ("GOC_COD", C), ("DIS_FLG", C), ("OST_COD", C),
                ("CPR_COD", C), ("CDD_DTE", D), ("AOV_NBR", I), ("SOV_COD", C), ("CPR_VAL", C)],
    "OFF_CODE_SOR": [("COO_COD", C), ("COJ_COD", C), ("JOO_COD", C), ("OFF_COD", C), ("VER_NBR", I),
                     ("LEN_TXT", C), ("STS_COD", C), ("CIT_TXT", C), ("Begindate", D), ("EndDate", D)],
    "Address": [("AddressId", I), ("IND_IDN", I), ("SNU_NBR", C), ("SNA_TXT", C), ("SUD_COD", C),
                ("SUD_NBR", C), ("CTY_TXT", C), ("PLC_COD", C), ("ZIP_TXT", C), ("COU_COD", C),
                ("LAT_NBR", F), ("LON_NBR", F)],
    "RegistrationEvent": [("IND_IDN", I), ("EventId", I), ("EVM_COD", C), ("EVT_DTE", D),
                          ("EVO_NBR", I), ("ORI_TXT", C)],
    "AddressEvent": [("AddressEventId", I), ("EventId", I), ("IND_IDN", I), ("PDV_COD", C), ("AddressId", I)],
    "Institute": [("InstituteId", I), ("INS_COD", C), ("INS_TXT", C)],
    "InstituteCampus": [("CampusId", I), ("InstituteId", I), ("CAM_TXT", C)],
    "Education": [("EducationId", I), ("IND_IDN", I), ("CampusId", I), ("EMP_FLG", C), ("STU_FLG", C),
                  ("UIN_TXT", C), ("UCM_TXT", C), ("UCT_TXT", C)],
    "EducationEvent": [("EducationEventId", I), ("EventId", I), ("IND_IDN", I), ("PDV_COD", C), ("EducationId", I)],
    "TableCodes": [("SchemaName", C), ("TBL_COD", C), ("COL_COD", C), ("VAL_COD", C), ("VAL_TXT", C), ("fkRef", C)],
    "TBL": [("TBL_IDN", I), ("TBL_COD", C), ("TBL_TXT", C), ("INQ_TXT", C), ("UPD_TXT", C), ("BATCH_ID", I)],
    "COL": [("COL_IDN", I), ("TBL_IDN", I), ("COL_COD", C), ("COL_TXT", C), ("BATCH_ID", I)],
    "VAL": [("VAL_IDN", I), ("COL_IDN", I), ("VAL_COD", C), ("VAL_TXT", C), ("ACT_COD", C), ("LNG_TXT", C),
            ("APP_COD", C), ("BATCH_ID", I)],
    "VAL_RELN": [("VLR_IDN", I), ("VAL_IDN", I), ("VAR_IDN", I), ("CMB_COD", C), ("BATCH_ID", I)],
    "PlaceCodes": [("PLT_COD", C), ("PLC_COD", C), ("PLC_TXT", C)],
}


def format_xml(cols):
    """A bcp XML format file, the shape load_registry_pg.parse_format reads."""
    tab, eol = "\\t", "\\r\\n"  # written literally, as bcp does
    fields = "\n".join(f'  <FIELD ID="{i}" xsi:type="CharTerm" TERMINATOR="{eol if i == len(cols) else tab}"/>'
                       for i in range(1, len(cols) + 1))
    columns = "\n".join(f'  <COLUMN SOURCE="{i}" NAME="{n}" xsi:type="{t}"/>'
                        for i, (n, t) in enumerate(cols, 1))
    return ('<?xml version="1.0"?>\n'
            '<BCPFORMAT xmlns="http://schemas.microsoft.com/sqlserver/2004/bulkload/format" '
            'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">\n'
            f" <RECORD>\n{fields}\n </RECORD>\n <ROW>\n{columns}\n </ROW>\n</BCPFORMAT>\n")


def ts(d):
    return f"{d.isoformat()} 00:00:00.0000000"


def generate(n_people):
    rnd = random.Random(SEED)
    rows = {t: [] for t in LAYOUT}
    people = []  # (name_txt, dob, dps) for the removal notice

    for code, desc, cite in OFFENSES:
        rows["OFF_CODE_SOR"].append(["TEX", "TEX", "TX", code, 1, desc, "A", cite, ts(date(2000, 1, 1)), ""])

    rows["Institute"].append([1, "DEMO", "DEMO STATE UNIVERSITY"])
    rows["InstituteCampus"].append([1, 1, "MAIN CAMPUS"])

    ids = dict(nam=1, dob=1, off=1, addr=1, evt=1, aev=1, edu=1, eev=1)
    for k in range(n_people):
        ind, per = 1000 + k, 5000 + k
        dps = f"99{k + 1:06d}"
        sex = "F" if rnd.random() < 0.1 else "M"
        first = rnd.choice(FIRST_F if sex == "F" else FIRST_M)
        last = rnd.choice(SURNAMES)
        dob = date(1950, 1, 1) + timedelta(days=rnd.randrange(0, 365 * 50))
        base = f"{last},{first}"
        people.append((base, dob, dps))

        rows["INDV"].append([ind, dps])
        inches = rnd.randrange(58, 78)  # 4'10" to 6'5", stored like DPS: feet then inches ("510")
        rows["PERSON"].append([ind, per, sex, rnd.choice("WBWWAI"), (inches // 12) * 100 + inches % 12,
                               rnd.randrange(130, 260), rnd.choice(["BRO", "BLK", "BLN", "GRY"]),
                               rnd.choice(["BRO", "BLU", "GRN", "HAZ"]), rnd.choice(["N", "H"])])
        rows["NAME"].append([ids["nam"], per, "B", base, last, first]); ids["nam"] += 1
        if rnd.random() < 0.3:  # an alias: first initial only, so it can't match another person's real name
            alias = first[0]
            rows["NAME"].append([ids["nam"], per, "S", f"{last},{alias}", last, alias]); ids["nam"] += 1
        rows["BRTHDATE"].append([ids["dob"], per, "B", ts(dob)]); ids["dob"] += 1
        rows["INDV_SOR"].append([ind, dps, rnd.choice(["1", "2", "3", "N"]), "N", "N", "", "", "N"])

        for _ in range(rnd.randrange(1, 4)):
            code = rnd.choice(OFFENSES)[0]
            when = dob + timedelta(days=rnd.randrange(365 * 18, 365 * 45))
            rows["Offense"].append([ind, ids["off"], "TEX", "TEX", "TX", code, 1, "", rnd.choice("YN"),
                                    rnd.choice(["APAR", "AINC", "APRO", "UNKN"]), "", ts(when), 1, "", ""])
            ids["off"] += 1

        city, county, zipc = rnd.choice(CITIES)
        addr = ids["addr"]; ids["addr"] += 1
        rows["Address"].append([addr, ind, str(rnd.randrange(100, 9999)), rnd.choice(STREETS), "", "",
                                city, "TX", zipc, county, "", ""])
        evt = ids["evt"]; ids["evt"] += 1
        rows["RegistrationEvent"].append([ind, evt, rnd.choice(["VER", "REG", "COS"]),
                                          ts(date(2026, 1, 1) + timedelta(days=rnd.randrange(0, 300))),
                                          1, "DEMO PD"])
        rows["AddressEvent"].append([ids["aev"], evt, ind, "VAL", addr]); ids["aev"] += 1
        if rnd.random() < 0.05:
            edu = ids["edu"]; ids["edu"] += 1
            rows["Education"].append([edu, ind, 1, "N", "Y", "DEMO STATE UNIVERSITY", "MAIN CAMPUS", "DENTON"])
            rows["EducationEvent"].append([ids["eev"], evt, ind, "VAL", edu]); ids["eev"] += 1

    # Code tables shaped like the real export's, so the app shows readable labels (R5).
    for tbl, col, val, txt in [
            ("Offense", "OST_COD", "AINC", "INCARCERATION"), ("Offense", "OST_COD", "APAR", "PAROLE/MANDATORY SUPERVISION"),
            ("Offense", "OST_COD", "APRO", "PROBATION/COMMUNITY SUPERVISION"),
            ("Offense", "OST_COD", "UNKN", "NOT REPORTED / UNKNOWN"),
            ("Offense", "COO_COD", "TEX", "Texas Offenses"), ("Offense", "COJ_COD", "TEX", "Texas"),
            ("PERSON", "RAC_COD", "W", "WHITE"), ("PERSON", "RAC_COD", "B", "BLACK"),
            ("PERSON", "RAC_COD", "A", "ASIAN"), ("PERSON", "RAC_COD", "I", "AMERICAN INDIAN"),
            ("INDV", "RSK_COD", "1", "High"), ("INDV", "RSK_COD", "2", "Moderate"), ("INDV", "RSK_COD", "3", "Low"),
            ("INDV", "RSK_COD", "N", "Not Reported"), ("AddressEvent", "PDV_COD", "VAL", "Texas Resident")]:
        rows["TableCodes"].append(["dbo", tbl, col, val, txt, ""])
    cch = {("PERSON", "SEX_COD"): [("M", "MALE"), ("F", "FEMALE")],
           ("PERSON", "HAI_COD"): [("BRO", "Brown"), ("BLK", "Black"), ("BLN", "Blonde or Strawberry"),
                                   ("GRY", "Gray or Partially Gray")],
           ("PERSON", "EYE_COD"): [("BRO", "BROWN"), ("BLU", "BLUE"), ("GRN", "GREEN"), ("HAZ", "HAZEL")],
           ("PERSON", "ETH_COD"): [("N", "NON-HISPANIC"), ("H", "HISPANIC")],
           ("ADDRESS", "COU_TXT"): [("121", "DENTON"), ("227", "TRAVIS"), ("057", "DALLAS"),
                                    ("101", "HARRIS"), ("071", "EL PASO")]}
    tbl_ids, col_id, val_id = {}, 0, 0
    for (tbl, col), values in cch.items():
        if tbl not in tbl_ids:
            tbl_ids[tbl] = len(tbl_ids) + 1
            rows["TBL"].append([tbl_ids[tbl], tbl, tbl, "", "", 1])
        col_id += 1
        rows["COL"].append([col_id, tbl_ids[tbl], col, col, 1])
        for val, txt in values:
            val_id += 1
            rows["VAL"].append([val_id, col_id, val, txt, "A", txt, "", 1])
    rows["VAL_RELN"].append([1, 1, 2, "", 1])
    rows["PlaceCodes"].append(["USS", "TX", "Texas"])
    return rows, people


# What the --update export changes relative to the base one (refresh.py's diff must find exactly this).
UPDATE_CHANGES = {"added": ["99000251"], "dropped": ["99000013"], "changed": ["99000011", "99000012"]}


def make_update(rows):
    """The next "biweekly" export: one person added, one dropped, one moved, one with a new offense."""
    rows = {t: [list(r) for r in rs] for t, rs in rows.items()}
    ind_of = {r[1]: r[0] for r in rows["INDV"]}
    moved, new_off, gone = ind_of["99000011"], ind_of["99000012"], ind_of["99000013"]
    for r in rows["Address"]:
        if r[1] == moved:
            r[2], r[3], r[6], r[8], r[9] = "77", "NEWPLACE AVE", "DALLAS", "75201", "057"
    max_off = max(r[1] for r in rows["Offense"])
    rows["Offense"].append([new_off, max_off + 1, "TEX", "TEX", "TX", "DEMO04", 1, "", "N", "APRO", "",
                            ts(date(2026, 11, 1)), 1, "", ""])
    pers = {r[0]: r[1] for r in rows["PERSON"]}
    gone_per = pers[gone]
    for t, col in [("INDV", 0), ("PERSON", 0), ("INDV_SOR", 0), ("Offense", 0), ("Address", 1),
                   ("RegistrationEvent", 0), ("AddressEvent", 2), ("Education", 1), ("EducationEvent", 2)]:
        rows[t] = [r for r in rows[t] if r[col] != gone]
    for t in ("NAME", "BRTHDATE"):
        rows[t] = [r for r in rows[t] if r[1] != gone_per]
    ind, per = max(ind_of.values()) + 1, max(pers.values()) + 1
    rows["INDV"].append([ind, "99000251"])
    rows["PERSON"].append([ind, per, "M", "W", 510, 180, "BRO", "BRO", "N"])
    rows["NAME"].append([max(r[0] for r in rows["NAME"]) + 1, per, "B", "NEWCOMER,ALEX", "NEWCOMER", "ALEX"])
    rows["BRTHDATE"].append([max(r[0] for r in rows["BRTHDATE"]) + 1, per, "B", ts(date(1980, 5, 5))])
    rows["INDV_SOR"].append([ind, "99000251", "3", "N", "N", "", "", "N"])
    rows["Offense"].append([ind, max_off + 2, "TEX", "TEX", "TX", "DEMO01", 1, "", "N", "APAR", "",
                            ts(date(2015, 3, 3)), 1, "", ""])
    return rows


def write_zip(path, rows):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for table, cols in LAYOUT.items():
            z.writestr(f"{ROOT}/SqlBcpFormatFiles/{table}.xml", format_xml(cols))
            buf = io.StringIO()
            for r in rows[table]:
                buf.write("\t".join("" if v is None else str(v) for v in r) + "\r\n")
            z.writestr(f"{ROOT}/{table}.txt", buf.getvalue())


def write_notice(path, people):
    lines = "\n".join(f"    {n}   {dob.isoformat()}   {dps}" for n, dob, dps in people)
    path.write_text(
        "This message is from Texas DPS Public SOR.  [DEMO - FAKE NOTICE FOR TESTING]\n"
        "The below records have been removed.\n"
        "Record(s):\n"
        f"{lines}\n\n"
        "If you have any questions regarding this notice, please contact TxSOR@dps.texas.gov.\n")


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("output_dir", nargs="?", default=str(Path(__file__).resolve().parent.parent / "data" / "demo"))
    ap.add_argument("--people", type=int, default=250)
    ap.add_argument("--update", action="store_true",
                    help="also write DEMO-FAKE_DATA-UPDATE.zip, the next export with known changes")
    a = ap.parse_args()

    out = Path(a.output_dir)
    out.mkdir(parents=True, exist_ok=True)
    rows, people = generate(a.people)
    write_zip(out / f"{ROOT}.zip", rows)
    write_notice(out / "demo_removal_notice.txt", people[:3])
    if a.update:
        write_zip(out / f"{ROOT}-UPDATE.zip", make_update(rows))
        print(f"wrote {out / (ROOT + '-UPDATE.zip')} (changes: {UPDATE_CHANGES})")
    print(f"wrote {out / (ROOT + '.zip')} ({len(people)} fake people, "
          f"{len(rows['Offense'])} offenses)")
    print(f"wrote {out / 'demo_removal_notice.txt'} (removes: "
          f"{', '.join(f'{n} {d}' for n, _, d in people[:3])})")


if __name__ == "__main__":
    main()
