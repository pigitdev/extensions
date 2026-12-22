((invocation (object_reference name: (identifier) @fn)
 parameter: (term value: (literal) @test.name) .) @test
 (#any-of? @fn "ok" "is" "isnt" "like" "unlike" "pass" "fail" "throws_ok" "lives_ok" "results_eq")
 (#match? @test.name "^'[^']+'$"))
