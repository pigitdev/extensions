require "minitest/autorun"

class CartTest < Minitest::Test
  def test_adds
    assert_equal 1, 1
  end

  def test_totals
    assert_equal 2, 1
  end

  def test_breaks
    raise "no cart"
  end

  def test_later
    skip
  end
end
