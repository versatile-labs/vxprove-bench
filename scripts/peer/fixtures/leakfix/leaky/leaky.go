package leaky

import "time"

func BlockedRecv() {
	ch := make(chan int)
	go func() { <-ch }()
}

func TickerLoop() {
	t := time.NewTicker(time.Millisecond)
	go func() {
		for range t.C {
		}
	}()
}

func TwoSleepers() {
	for i := 0; i < 2; i++ {
		go func() { time.Sleep(time.Hour) }()
	}
}

func Joined() int {
	res := make(chan int)
	go func() { res <- 42 }()
	return <-res
}
