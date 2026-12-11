package mini

func Clamp(x, lo, hi int) int {
	if x < lo {
		return lo
	}
	if x > hi {
		return hi
	}
	return x
}

func Sum(xs []int) int {
	total := 0
	for _, x := range xs {
		total += x
	}
	return total
}

func Neg(x int) int {
	return -x
}

func Count(n int) int {
	n++
	return n
}

func Untested(a, b int) int {
	return a * b
}
