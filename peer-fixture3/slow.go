package mini3

func A(a, b int) int {
	if a < b {
		return a
	}
	return b
}

func B(a, b int) int {
	if a > b {
		return a + 1
	}
	return b - 1
}

func C(a int) int { return a * 2 }
