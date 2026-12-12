package mini3

import (
	"testing"
	"time"
)

func TestSlow(t *testing.T) {
	time.Sleep(2 * time.Second)
	if A(1, 2) != 1 || B(3, 2) != 4 || C(2) != 4 {
		t.Fatal("slow")
	}
}
