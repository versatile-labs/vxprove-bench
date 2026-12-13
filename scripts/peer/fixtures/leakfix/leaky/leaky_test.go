package leaky

import "testing"

func TestBlockedRecv(t *testing.T) {
	BlockedRecv()
}

func TestTickerLoop(t *testing.T) {
	TickerLoop()
}

func TestTwoSleepers(t *testing.T) {
	TwoSleepers()
}

func TestJoined(t *testing.T) {
	if Joined() != 42 {
		t.Fatal("bad")
	}
}

func TestPlain(t *testing.T) {
	if 1+1 != 2 {
		t.Fatal("bad")
	}
}
