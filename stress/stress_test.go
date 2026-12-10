package stress

import "testing"

func TestRun(t *testing.T) {
	if Run(100_000_000) == 0 {
		t.Fatal("zero")
	}
}

func TestMany(t *testing.T) {
	if Many(20_000_000) == 0 {
		t.Fatal("zero")
	}
}
