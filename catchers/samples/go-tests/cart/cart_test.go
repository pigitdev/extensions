package cart

import "testing"

func TestAdds(t *testing.T) {}

func TestTotals(t *testing.T) {
	t.Run("with tax", func(t *testing.T) { t.Errorf("got %d, want 2", 1) })
}

func TestLater(t *testing.T) { t.Skip("later") }
