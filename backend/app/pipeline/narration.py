"""What a narration says: the payment mode and the other party."""

import re

MODES = [
    ("UPI", r"\bupi(a[rb]|out)?\b"),
    ("NEFT", r"\bneft"),
    ("IMPS", r"\bimps(a[rb])?\b|\bmmt\b"),
    ("RTGS", r"\brtgs\b"),
    ("ATM", r"\b(atm|atw|nwd|eaw)\b"),
    ("MANDATE", r"\b(ach|nach|ecs|mandate|si|emi)\b"),
    ("CHEQUE", r"\b(chq|cheque|clg|clearing)\b"),
]
NOISE = re.compile(
    r"^(upi|upia[rb]|neft|imps|rtgs|mmt|ach|nach|ecs|atm|dr|cr|d|c|p2a|p2m|inb|wdl|dep|tfr|to|by|transfer"
    r"|(wdl|dep) tfr( \w+)?|(neft|rtgs|ach|nach) ?(dr|cr|d|c)"
    r"|recd|inet|impsa[rb]|bna|atw|ift|(cr|dr)|p2al|ib funds transfer (cr|dr)"
    r"|n|bil|atm (cash|wdl).*|cash dep.*|interest.*|payment|paym|pay|sent|bil|pos|mandate"
    r"|si|emi|loan|chq|cheque|clg|ref|no|bank|[a-z]{4}0\w{6}"
    r"|by (neft |rtgs |imps )?(trf|transfer)|(neft|rtgs|imps) trf)$",
    re.I,
)
LOAN_INSTALMENT = "LO_03"
LOAN_DISBURSAL = "LO_05"
REVERSAL = "RE_23"
TAGGED = {"RE_17", REVERSAL, "FA_01", LOAN_INSTALMENT, LOAN_DISBURSAL}


def payment_mode(description: str) -> str:
    text = description.replace("_", " ")
    return next((mode for mode, pattern in MODES if re.search(pattern, text, re.I)), "OTHER")


UPI_START = re.compile(r"\bUPI(?:A[RB]| ?IN| ?OUT)?(?=[/-])", re.I)
UPI_FILLER = re.compile(r"^(upi.*|payment.*|paym?|sent.*|na|collect.*|\W*)$", re.I)
UPI_REFERENCE = re.compile(r"[A-Za-z]{0,6}\d{6,}")  # also "<letters><digits>"
CLOCK = re.compile(r"\d{1,2}:\d{2}(:\d{2})?")
STARTS_WITH_TIME = re.compile(r"\d{1,2}:\d{2}:\d{2} ")
# "UPI:<ref>:<ID>(<name>", cut off wherever the column ends
UPI_WITH_BRACKET = re.compile(r"UPI:\d+:([^()\s:]*@[^()\s:]*)(?:\(([^):]*))?", re.I)


def _words(text: str) -> str:
    return " ".join(text.split())


def upi_party(description: str) -> tuple[str, str]:
    """The other party's name and UPI ID, as far as the narration has them.

    Banks order the parts differently:
      UPI/<ref>/DR/<name>/<bank>/<ID>    UPI/DR/<ref>/<name>/<bank>/<ID>   (also UPIAR, UPIAB)
      UPI/P2A/<ref>/<name>/<bank>        UPI/<name>/<ref>/...
      UPI/<ref>/<time>/UPI/<ID>          UPI IN/<ref>/<ID>                 UPIOUT/<ref>/<ID>
      UPI-<name>-<ID>-<IFSC>-<ref>       UPI-DR-<ref>-<name>-<bank>
      <ref>/<name>/<bank>/<ID>/UPI/<ref>/...                               (the party comes first)
      <app>/UPI/TRTR/<ref>/<bank>/<name>/...
      UPI:<ref>:<ID>(<name>)
    """
    if bracket := UPI_WITH_BRACKET.match(description):
        return _words(bracket[2] or ""), bracket[1]
    start = UPI_START.search(description)
    if not start:
        return "", ""
    rest = description[start.end() + 1 :]
    before = [_words(part) for part in description[: start.start()].split("/")]
    told = next((index for index, part in enumerate(before) if "@" in part), 0)
    if told >= 2 and before[told - 2].replace(" ", "").isalpha():
        return before[told - 2], ""
    if two_after := re.match(r"TRTR/\d+/[^/]*/([^/]+)", rest, re.I):
        return _words(two_after[1]), ""
    if description[start.end()] == "-":
        return _dashed_upi_party(rest)
    parts = [_words(part) for part in rest.split("/")]
    codes = 0
    has_ref = had_type = False
    for part in parts:
        if not had_type and re.fullmatch(r"DR|CR|REV|P2A|P2M", part, re.I):
            had_type = True
        elif not has_ref and (part.isdigit() or had_type and UPI_REFERENCE.fullmatch(part)):
            has_ref = True
        elif (
            (part.isdigit() or CLOCK.fullmatch(part))
            and not had_type
            and "UPI" in (parts[codes + 1 : codes + 2])
        ):
            had_type = True  # a time
        else:
            break
        codes += 1
    parts = parts[codes:]
    if not parts:
        return "", ""
    if had_type and parts[0].upper() == "UPI":  # <ref>/<time>/UPI/<ID>
        return "", parts[1] if len(parts) > 1 else ""
    if had_type:
        personal = re.match(r"P2[AM]\b", rest, re.I)
        return parts[0], "" if personal or len(parts) < 3 else parts[2]
    if has_ref:  # <ref>/<ID>
        return ("", "") if UPI_FILLER.match(parts[0]) else ("", parts[0])
    return parts[0], ""


def _dashed_upi_party(rest: str) -> tuple[str, str]:
    if direct := re.match(r"(?:DR|CR)-\d+-([^-]+)", rest, re.I):
        return _words(direct[1]), ""
    name, _, after = rest.partition("-")
    handle = re.match(r"[^@/]*@\w*", after)
    return _words(name), _words(handle[0]) if handle else ""


SEPARATED = re.compile(r"[/*|:@-]")
MODE_BEFORE_NAME = re.compile(r"(NEFT|RTGS|IMPS) [A-Za-z][^/]*?/", re.I)
MODE_AT_AN_END = re.compile(r"^(neft|rtgs|imps) (?=\S)|(?<=\S) (neft|rtgs|imps)$", re.I)
UPI_BY_REFERENCE = re.compile(r"UPI/RRN \d+", re.I)  # "UPI/RRN <reference>/...": no name


def counterparty(description: str) -> str:
    """The first part of the narration that looks like a name rather than a code."""
    if UPI_BY_REFERENCE.match(description):
        return ""
    name, handle = upi_party(description)
    if name or handle:
        return (name or handle).upper()
    if UPI_START.search(description):
        return ""
    if not SEPARATED.search(description) and mode_label(description) == "OTHER":
        return ""  # a plain sentence: CRIF names nobody
    description = re.sub(r"\bNEFT [A-Z]+\d+ ", "", description)
    if MODE_BEFORE_NAME.match(description):  # "NEFT SOME NAME /BANK/REF"
        description = description.split(" ", 1)[1]
    description = re.sub(r" [A-Z]{4,5}[A-Z0-9]*\d{3,}$", "", description)  # NEFT reference
    for part in re.split(r"[/*|:]|(?<=\S)-|-(?=\S)", description):
        name = MODE_AT_AN_END.sub("", _words(part)).strip()
        name = re.sub(r"(?<=[A-Za-z]) [A-Z]{2,5}[A-Z0-9]*\d{3,}$", "", name)  # a reference after it
        letters = sum(char.isalpha() for char in name)
        if letters < 3 or "@" in name or NOISE.match(name):
            continue
        if letters >= 0.7 * len(name.replace(" ", "")):
            return name.upper()
    return ""


def party_name(description: str, name: str) -> str:
    """The name as CRIF writes it: in lower case, followed by the UPI ID if there is one."""
    _, handle = upi_party(description)
    if not name and description.isdigit():
        return description
    if STARTS_WITH_TIME.match(description) and name:
        handle = ""  # CRIF leaves the ID out where the narration begins with the time
    return (name if handle.upper() == name else f"{name} {handle}").strip().lower()


# CRIF's names for the payment mode, from the narration. The first match wins.
MODE_LABELS = [
    ("REVERSAL", r"^rev:|\brvsl\b|\breversal\b"),
    ("SWEEP", r"^sweep\b"),
    ("AEPS", r"^aeps\b|-aeps-"),
    ("PCD", r"^pcd/"),
    ("ECOM", r"^ecom\b"),
    ("ATD", r"^atd/"),
    ("MBK", r"^mbk/"),
    ("IMPS", r"^mb/imps/"),
    ("MB_TRANSFER", r"^mo?b/"),
    ("UPI", r"\bupi(a[rb]|out|in)?\b|\bupi\d{9,}(dr|cr)"),
    ("NEFT", r"\bneft"),
    ("IMPS", r"\bimps(a[rb])?\b"),
    ("RTGS", r"\brtgs"),
    ("ACH", r"\bn?ach\b"),
    ("ECS", r"\becs\b"),
    ("EMI", r"^emi\b"),
    ("POS", r"\bpos\b"),
    ("CHEQUE", r"^chq dep\b|^by clg\b"),
    ("DD", r"^dd issue\b"),
]


def mode_label(description: str) -> str:
    text = description.replace("_", " ")
    return next((m for m, pattern in MODE_LABELS if re.search(pattern, text, re.I)), "OTHER")


def additional_information(description: str, category: str) -> str:
    """CRIF's "<tag>|<mode>". It tags the categories of transfers, loans and reversals."""
    return f"{'IND_CE' if category in TAGGED else ''}|{mode_label(description)}"
