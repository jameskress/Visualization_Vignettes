"""What counts as a file path in a published record: one rule for run_tests.py,
which leaves such paths out, and check_submission.py, which refuses a record
that has one. No imports but re: run_tests.py runs on compute nodes."""
import re

# An absolute or home path anywhere in a string: /home/me/x, --file=~/x,
# -L/home/me/lib, --prefix/home/me, file:///home/me, //home/me, ~me/x,
# $HOME/x, C:\Users\me, \\server\share. "MB/s", "and/or" and "https://..."
# are not. After a character that ends a word, as in "(Blackwell)/PCIe/SSE2",
# or an option's name, only under a directory that such paths start with.
_HOME = r"\$\{?[A-Za-z_]\w*\}?|~(?:[A-Za-z][\w.-]*)?"
_ROOT = (
    r"/(?:home|[Uu]sers?|root|private|p?scratch\w*|projects?|work|data|lustre|gpfs|"
    r"nfs|beegfs|afs|cvmfs|vast|nobackup|storage|export|cluster|global|Volumes|"
    r"ibex|apps?|sw|software|opt|usr|var|tmp|mnt|media|srv|etc)\d*"
)
_WINDOWS = r"[A-Za-z]:[\\/]|\\\\\w"
_OPENS = r"(?:^|[\s=:,;|@`'\"(\[{<>])"
PRIVATE_PATH = re.compile(
    r"(?:{opens}(?:--?[A-Za-z])?|file://|(?:^|[\s='\"(,;])/)"
    r"(?:(?:{home}|/[^\s/:,'\"=]+)/|{windows})[^\s]"
    r"|(?:[)\]}}%!?#*+&-]|{opens}--?[A-Za-z][A-Za-z0-9-]{{0,40}})"
    r"(?:(?:{home}|{root})/|{windows})[^\s]".format(
        opens=_OPENS, home=_HOME, root=_ROOT, windows=_WINDOWS
    )
)
