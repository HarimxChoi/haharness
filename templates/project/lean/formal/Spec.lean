/-! Statements only. A person compares each one with its claim in `claims.json`; lanes cannot edit this file. -/

namespace Spec

/-- Example: the stored size is the sum of its parts. -/
def total (parts : List Nat) : Nat := parts.foldl (· + ·) 0

def total_append : Prop := ∀ a b : List Nat, total (a ++ b) = total a + total b

end Spec
