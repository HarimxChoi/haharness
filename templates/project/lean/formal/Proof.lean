import Spec

namespace Proof

private theorem foldl_add (l : List Nat) (n : Nat) : l.foldl (· + ·) n = n + l.foldl (· + ·) 0 := by
  induction l generalizing n with
  | nil => simp
  | cons x xs ih => simp only [List.foldl_cons]; rw [ih (n + x), ih (0 + x)]; omega

theorem total_append : Spec.total_append := by
  intro a b
  simp only [Spec.total, List.foldl_append]
  exact foldl_add b _

end Proof
