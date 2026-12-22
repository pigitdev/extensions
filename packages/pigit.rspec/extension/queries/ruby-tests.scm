((call method: (identifier) @fn arguments: (argument_list . (string (string_content) @test.name))) @test
 (#any-of? @fn "it" "specify" "test"))
((method name: (identifier) @test.name) @test
 (#match? @test.name "^test_"))
