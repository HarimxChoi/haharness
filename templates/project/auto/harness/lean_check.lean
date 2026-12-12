import Lean
open Lean

/-! Compares each proof with its locked statement by name in the compiled files, without loading their syntax or macros. -/

/-- Collects every constant that `c` rests on. -/
partial def visit (env : Environment) (c : Name) : StateM NameSet Unit := do
  if (← get).contains c then return
  modify (·.insert c)
  let some info := env.find? c | return
  let mut next := info.type.getUsedConstants
  if let some v := info.value? (allowOpaque := true) then next := next ++ v.getUsedConstants
  if let .inductInfo i := info then next := next ++ i.ctors.toArray
  for d in next do visit env d

def moduleOf (env : Environment) (c : Name) : Name :=
  ((env.getModuleIdxFor? c).bind (env.header.moduleNames[·.toNat]?)).getD .anonymous

def problem (env : Environment) (spec proof : Name) : String := Id.run do
  let some s := env.find? spec | return s!"there is no {spec}"
  if moduleOf env spec != `Spec then return s!"{spec} is not in the locked Spec.lean"
  let .defnInfo d := s | return s!"{spec} must be a def"
  if d.type != .sort .zero then return s!"{spec} must be a statement (a Prop)"
  let some (.thmInfo p) := env.find? proof | return s!"there is no theorem {proof}"
  if p.type != .const spec [] then return s!"does not match its locked statement; write it as `theorem {proof} : {spec}`"
  return ""

/-- First argument: the project's own modules, comma-separated. The rest: names to check. -/
def main : List String → IO UInt32
  | [] => return 1
  | own :: names => do
    initSearchPath (← findSysroot)
    let env ← importModules #[{module := `Spec}, {module := `Proof}] {}
    let own := (own.splitOn ",").map String.toName
    if let some i := env.getModuleIdx? `Spec then
      for m in env.header.moduleData[i.toNat]!.imports do
        if own.contains m.module then
          IO.println (Json.mkObj [("name", "Spec.lean"), ("problem", s!"imports {m.module}, which is not locked; keep definitions in Spec.lean"), ("axioms", toJson (#[] : Array String))]).compress
    for n in names do
      let (spec, proof) := (`Spec ++ n.toName, `Proof ++ n.toName)
      let (_, used) := (visit env proof).run {}
      let axioms := used.toArray.filter fun c => (env.find? c) matches some (.axiomInfo _) | none
      IO.println (Json.mkObj [("name", n), ("problem", problem env spec proof), ("axioms", toJson (axioms.map toString))]).compress
    return 0
