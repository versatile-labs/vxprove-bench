import json, sys

data = json.load(open(sys.argv[1]))
for m in data["mutation"]["mutants"]:
    if m["file"].endswith("version7.go") and 90 <= m["line"] <= 101:
        print("version7", m["line"], m.get("column"), m["operator"], m["status"])
