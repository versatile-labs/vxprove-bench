import json, sys

path, start, end, name, mode = sys.argv[1:6]
try:
    summary = json.load(open(path))["summary"]
except Exception as ex:
    summary = {"error": str(ex)}
print(name, "confirm=" + mode, "wall_s=%.1f" % (float(end) - float(start)), "killed=", summary.get("killed"), "survived=", summary.get("survived"), "mutants=", summary.get("mutants"), summary.get("error", ""))
