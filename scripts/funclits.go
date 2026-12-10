package main

import (
	"encoding/json"
	"go/ast"
	"go/parser"
	"go/token"
	"io/fs"
	"os"
	"path/filepath"
	"strings"
)

type fileInfo struct {
	Generated bool     `json:"generated"`
	Closures  [][2]int `json:"closures"`
}

func main() {
	root := os.Args[1]
	out := map[string]*fileInfo{}
	_ = filepath.WalkDir(root, func(p string, d fs.DirEntry, err error) error {
		if err != nil {
			return nil
		}
		if d.IsDir() {
			if n := d.Name(); n == ".git" || n == "vendor" || n == "testdata" {
				return filepath.SkipDir
			}
			return nil
		}
		if !strings.HasSuffix(p, ".go") || strings.HasSuffix(p, "_test.go") {
			return nil
		}
		fset := token.NewFileSet()
		af, perr := parser.ParseFile(fset, p, nil, parser.ParseComments)
		if perr != nil {
			return nil
		}
		rel, _ := filepath.Rel(root, p)
		fi := &fileInfo{Closures: [][2]int{}}
		for _, cg := range af.Comments {
			for _, c := range cg.List {
				if strings.Contains(c.Text, "Code generated") && strings.Contains(c.Text, "DO NOT EDIT") {
					fi.Generated = true
				}
			}
		}
		ast.Inspect(af, func(n ast.Node) bool {
			if fl, ok := n.(*ast.FuncLit); ok {
				fi.Closures = append(fi.Closures, [2]int{fset.Position(fl.Pos()).Line, fset.Position(fl.End()).Line})
			}
			return true
		})
		out[filepath.ToSlash(rel)] = fi
		return nil
	})
	_ = json.NewEncoder(os.Stdout).Encode(out)
}
