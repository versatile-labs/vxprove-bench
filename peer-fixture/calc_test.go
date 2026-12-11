package mini

import "testing"

func TestClamp(t *testing.T) {
	if Clamp(5, 0, 10) != 5 {
		t.Fatal("mid")
	}
	if Clamp(-1, 0, 10) != 0 {
		t.Fatal("lo")
	}
	if Clamp(11, 0, 10) != 10 {
		t.Fatal("hi")
	}
}

func TestSum(t *testing.T) {
	if Sum([]int{1, 2, 3}) != 6 {
		t.Fatal("sum")
	}
}

func TestNeg(t *testing.T) {
	_ = Neg(3)
}

func TestCount(t *testing.T) {
	_ = Count(1)
}
