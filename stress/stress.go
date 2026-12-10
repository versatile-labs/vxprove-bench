package stress

func Mix(x int) int { return x*31 + 7 }

func Step(x int) int {
	if x&1 == 0 {
		return Mix(x) ^ (x >> 3)
	}
	return Mix(x+1) + x
}

func Run(n int) int {
	s := 0
	for i := 0; i < n; i++ {
		s += Step(i)
	}
	return s
}

func Parse(b []byte) int {
	n := 0
	for _, c := range b {
		n = n*10 + int(c-'0')
	}
	return n
}

func Many(n int) int {
	s := 0
	buf := []byte("123456")
	for i := 0; i < n; i++ {
		s += Parse(buf)
	}
	return s
}
