package clean

import "sync"

func SumParallel(xs []int) int {
	var wg sync.WaitGroup
	var mu sync.Mutex
	total := 0
	for _, x := range xs {
		wg.Add(1)
		go func() {
			defer wg.Done()
			mu.Lock()
			total += x
			mu.Unlock()
		}()
	}
	wg.Wait()
	return total
}

func Pipe() int {
	ch := make(chan int)
	done := make(chan struct{})
	n := 0
	go func() {
		for v := range ch {
			n += v
		}
		close(done)
	}()
	for i := 0; i < 10; i++ {
		ch <- i
	}
	close(ch)
	<-done
	return n
}
