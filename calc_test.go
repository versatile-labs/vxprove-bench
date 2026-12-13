package calc

import "testing"

func TestAdd(t *testing.T) {
	if Add(2, 3) != 5 {
		t.Fatal("add")
	}
}

func TestMax(t *testing.T) {
	if Max(2, 3) != 3 || Max(5, 1) != 5 {
		t.Fatal("max")
	}
}

func TestClamp(t *testing.T) {
	if Clamp(5, 0, 3) != 3 || Clamp(-1, 0, 3) != 0 || Clamp(0, 0, 3) != 0 || Clamp(2, 0, 3) != 2 {
		t.Fatal("clamp")
	}
}
