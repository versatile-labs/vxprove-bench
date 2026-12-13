import os, re, sys

mode, d, name = sys.argv[1], sys.argv[2], sys.argv[3]
if mode == "main":
    src = 'package %s\n\nimport (\n\t"testing"\n\n\t"go.uber.org/goleak"\n)\n\nfunc TestMain(m *testing.M) {\n\tgoleak.VerifyTestMain(m)\n}\n' % name
    open(os.path.join(d, "zz_goleak_main_test.go"), "w").write(src)
else:
    pat = re.compile(r"^(func Test\w+\(t \*testing\.T\) \{)$", re.M)
    for f in os.listdir(d):
        if not f.endswith("_test.go"):
            continue
        p = os.path.join(d, f)
        s = open(p).read()
        s = pat.sub(r"\1\n\tdefer goleak.VerifyNone(t, goleak.IgnoreCurrent())", s)
        s = s.replace("import \"testing\"", "import (\n\t\"testing\"\n\n\t\"go.uber.org/goleak\"\n)", 1)
        open(p, "w").write(s)
