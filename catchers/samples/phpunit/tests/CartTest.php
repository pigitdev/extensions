<?php

use PHPUnit\Framework\TestCase;

class CartTest extends TestCase
{
    public function testAdds()
    {
        $this->assertSame(1, 1);
    }

    public function testTotals()
    {
        $this->assertSame(2, 1);
    }

    public function testLater()
    {
        $this->markTestSkipped("later");
    }
}
