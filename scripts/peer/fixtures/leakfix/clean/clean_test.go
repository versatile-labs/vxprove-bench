package clean

import "testing"

func TestSumParallel(t *testing.T) {
	if SumParallel([]int{1, 2, 3, 4}) != 10 {
		t.Fatal("bad")
	}
}

func TestPipe(t *testing.T) {
	if Pipe() != 45 {
		t.Fatal("bad")
	}
}

func TestPlain(t *testing.T) {
	if 2*2 != 4 {
		t.Fatal("bad")
	}
}
