((call target: (identifier) @fn (arguments . (string (quoted_content) @test.name))) @test
 (#eq? @fn "test"))
