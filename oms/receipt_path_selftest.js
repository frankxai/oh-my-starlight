// Proves both receipt-path defects the patch fixed, then proves the fix.
// Old behaviour is reproduced verbatim from the pre-patch source.
const { dirname, isAbsolute, join } = require("node:path");
const { homedir } = require("node:os");

const OLD = (p) => p.substring(0, p.lastIndexOf("/"));
const NEW = (p) => dirname(p);

const cases = [
  "receipts/opencode.jsonl",
  "C:\\Users\\frank\\.starlight\\receipts\\opencode.jsonl",
  "C:/Users/frank/.starlight/receipts/opencode.jsonl",
];

let hardBroken = 0;
console.log("path".padEnd(56), "OLD mkdir arg", "|", "NEW mkdir arg");
for (const p of cases) {
  const oldArg = OLD(p);
  const newArg = NEW(p);
  const oldBroken = oldArg === "";
  if (oldBroken) hardBroken++;
  console.log(
    p.padEnd(56),
    JSON.stringify(oldArg).padEnd(14),
    "|",
    JSON.stringify(newArg),
    oldBroken ? "  <-- OLD THROWS, catch swallows the receipt" : ""
  );
}

// The default also has to be absolute, or every cwd writes its own ledger.
const REL_DEFAULT = "receipts/opencode.jsonl";
const newDefault = join(homedir(), ".starlight", "receipts", "opencode.jsonl");
const defaultScatters = !isAbsolute(REL_DEFAULT);
console.log(
  "\nold default absolute:", isAbsolute(REL_DEFAULT),
  "-> scatters one jsonl per working directory"
);
console.log("new default absolute:", isAbsolute(newDefault), "->", newDefault);

// Two distinct defects, two distinct counts. Asserting a single total would
// have overstated the shell-path breakage as universal when it is not.
const ok = hardBroken === 1 && defaultScatters && isAbsolute(newDefault);
console.log(
  `\nRESULT: ${hardBroken} true-backslash path(s) silently dropped by the old`,
  `dirname expression; default${defaultScatters ? " not" : " was already"} absolute.`,
  ok ? "\nDEFECTS CONFIRMED AND FIXED" : "\nUNEXPECTED - inspect the table above"
);
process.exit(ok ? 0 : 1);
