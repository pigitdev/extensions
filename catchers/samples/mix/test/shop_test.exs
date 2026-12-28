defmodule ShopTest do
  use ExUnit.Case

  test "adds" do
    assert 1 == 1
  end

  test "totals" do
    assert 1 == 2
  end

  @tag :skip
  test "later" do
    assert true
  end
end
