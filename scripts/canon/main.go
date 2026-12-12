package main

import (
	"bytes"
	"go/format"
	"go/parser"
	"go/token"
	"io"
	"os"
)

func main() {
	src, _ := io.ReadAll(os.Stdin)
	f, err := parser.ParseFile(token.NewFileSet(), "x.go", src, 0)
	if err != nil {
		os.Stdout.Write(src)
		os.Exit(3)
	}
	var b bytes.Buffer
	if format.Node(&b, token.NewFileSet(), f) != nil {
		os.Stdout.Write(src)
		os.Exit(3)
	}
	os.Stdout.Write(b.Bytes())
}
