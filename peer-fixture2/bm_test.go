package mini2

import "testing"

func TestAll(t *testing.T) {
	if Mod(7, 4) != 3 || And(6, 3) != 2 || Or(6, 3) != 7 || Xor(6, 3) != 5 {
		t.Fatal("bits")
	}
	if Shl(1, 3) != 8 || Shr(8, 3) != 1 || Plus(2) != 2 || Minus(2) != -2 {
		t.Fatal("shift")
	}
	_ = Add(1, 2)
	_ = Mul(2, 3)
}
