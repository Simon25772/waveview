proc biased {a b} {expr {$a+$b+.25}}
set a [sx_create_function combinebias -proc biased -arguments {{a scalar|real} {b scalar|real}} -returntype scalar]
puts "CHECK registered [string length $a]"
puts "CHECK scalar [sx_equation {combinebias(3,2)}]"
exit
