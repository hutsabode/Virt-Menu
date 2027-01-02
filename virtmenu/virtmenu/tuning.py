"""The small settings: values that virtual-virtman has always had fixed in its code, and that a person may want to have otherwise.

Each one is a name at the top of a module, such as WAIT in all_off.py, with a comment there that says what it does. That stays the one place where the usual value is. This
file only has a table with what the person sees of each: its words, its limits, and what can go wrong. The file with the settings keeps what differs from the usual value, under
"tuned", as {"all_off.WAIT": 600}. When the program starts, apply() puts those values into their modules, and everything that reads the name from then on gets the new value.

To make one more value a setting, add a line to GROUPS. Two things have to be so, and tests/test_tuning.py checks both:
- The name is read while the program runs, not once while its module is loaded. The default of a function's parameter is read then, so it can't be used there.
- A module that takes the name over with "from x import NAME" has a copy of its own, which has to be named under "also".

Nothing here is for the parts that run as root, such as virtmenu-gpu: they don't read the person's file, and must not trust it. The rule that two running VMs never share a
disk or hardware is no setting either, because the person wants it firm.

No GTK here. The pages are in tuning_pages.py."""
import importlib
from dataclasses import dataclass, field

from . import ahead
from .debug import log


@dataclass
class Setting:
    """One small setting."""
    name: str                                   # "module.NAME", or "module.Class.NAME"
    text: str                                   # what stands before the field
    kind: str = "number"                        # number, choice, check, colour or folder
    low: float = 0                              # of a number, as the person sees it
    high: float = 0
    step: float = 1
    unit: str = ""
    per: float = 1                              # how much of the value in the code one of the person's units is: 60 for minutes, where the code has seconds
    choices: tuple = ()                         # of a choice: ((value, words), …)
    hint: str = ""
    warn: object = None                         # a function that gets the value as the person sees it, and gives a warning or "". It shows only once such a value is chosen
    also: tuple = ()                            # other modules that have a copy of the name
    later: bool = False                         # it counts from the next start of virtual-virtman, because the window is built with it
    usual: object = field(default=None, init=False)     # the value in the code. found() reads it before anything is changed


def under(limit, words):
    """A warning for values below a limit."""
    return lambda x: words if x < limit else ""


def over(limit, words):
    """A warning for values above a limit."""
    return lambda x: words if x > limit else ""


def only(words):
    """Warnings for some of the choices: {value: words}."""
    return lambda x: words.get(x, "")


S = Setting
AS_USUAL = ("", "As usual")
OPEN_NOW = "Displays that are open already change when they are opened again."

# {id of the page: (title, what the page is about, [(heading, [Setting, …])])}. Which category of the list each page belongs to is in menu.py, see CATEGORIES there
GROUPS = {
    "newdisk": ("Disk and network of new VMs", "How the disk and the network card of every VM that you create from now on are set up. VMs that exist already stay as they are.", [
        ("Disk", [
            S("newvm.CACHE", "Cache", "choice", choices=(AS_USUAL, ("none", "none"), ("writeback", "writeback"), ("writethrough", "writethrough"), ("directsync", "directsync"), ("unsafe", "unsafe")),
              hint="Whether what the VM reads and writes also stays in this computer's memory. As usual is QEMU's own choice, writeback.",
              warn=only({"unsafe": "The VM is told that its data is on the disk when it isn't yet. If this computer crashes or loses power, the VM's whole disk can be damaged.",
                         "writethrough": "Each write waits for the real disk, so the VM writes much more slowly.", "directsync": "Each write waits for the real disk, so the VM writes much more slowly."})),
            S("newvm.IO", "Way of writing", "choice", choices=(AS_USUAL, ("native", "native"), ("threads", "threads"), ("io_uring", "io_uring")), hint="Which of Linux' ways QEMU uses for reading and writing.",
              warn=only({"native": "libvirt only takes this with the cache none or directsync. With another one, new VMs can't be created."})),
            S("newvm.DISCARD", "Room that the VM frees", "choice", choices=(AS_USUAL, ("unmap", "Give it back to this computer"), ("ignore", "Keep it")),
              hint="What happens when the VM's system reports deleted files, which is called TRIM.",
              warn=only({"ignore": "The file of a disk that grows then never gets smaller by itself."})),
            S("newvm.ZEROES", "Zeroes that the VM writes", "choice", choices=(AS_USUAL, ("off", "Write them"), ("on", "Note them as empty"), ("unmap", "Give their room back")),
              hint="Looking for them saves room and costs a little processor time.",
              warn=only({"unmap": "This only gives room back together with “Give it back to this computer” above. Without that it is the same as noting them as empty."}))]),
        ("Network card", [
            S("newvm.NIC", "Model", "choice", choices=(AS_USUAL, ("virtio", "virtio"), ("e1000e", "e1000e"), ("e1000", "e1000"), ("rtl8139", "rtl8139")),
              hint="As usual fits the system that you install. A DOS computer, an older one and a machine from VirtualBox always keep the card that they need.",
              warn=only({"virtio": "Windows has no driver for it on its own disc. Without the driver disc, a new Windows VM has no network.", "rtl8139": "This is a card for 100 Mbit/s from about 2000."})),
            S("newvm.QUEUES", "Queues", low=0, high=64, hint="Over how many processors the network's work is spread. 0 is as usual, one. It only counts with the model virtio.",
              warn=over(16, "More queues than the VM has threads bring nothing, and a VM with too many may not start."))])]),
    "newparts": ("Small parts of new VMs", "What every VM that you create from now on gets besides what the page Create asks for. VMs that exist already stay as they are.", [
        ("Devices", [
            S("newvm.BALLOON", "Memory balloon", "choice", choices=(AS_USUAL, ("none", "Leave it out")), hint="With it, this computer can ask a running VM for memory back.",
              warn=only({"none": "The memory of such a VM can't be changed while it runs, and Performance shows less about it."})),
            S("newvm.RNG", "Random numbers from this computer", "choice", choices=(AS_USUAL, ("none", "Leave them out")), hint="The VM needs them for keys and secure connections.",
              warn=only({"none": "A Linux VM can wait for a long time at its first start, until it has collected enough random numbers itself."})),
            S("newvm.WATCHDOG", "When the VM's system hangs", "choice", choices=(AS_USUAL, ("reset", "Restart the VM"), ("poweroff", "Turn it off"), ("pause", "Stop it and keep it as it is"), ("none", "Do nothing")),
              hint="Adds a watchdog card, i6300esb. It only acts once a program in the VM uses it, such as watchdog in Linux.",
              warn=only({k: "If the watchdog program in the VM is stopped or the VM is only busy, this happens as well, and unsaved work is lost." for k in ("reset", "poweroff")}))]),
        ("Behaviour", [
            S("newvm.CRASH", "After a crash", "choice", choices=(AS_USUAL, ("restart", "Start it again"), ("preserve", "Keep it for a look"), ("destroy", "Turn it off")), hint="When the VM's system reports that it has crashed.",
              warn=only({"restart": "A VM that crashes at every start then starts again and again.", "preserve": "A crashed VM keeps its memory and its hardware until you force it off."})),
            S("newvm.CLOCK", "Clock at the start", "choice", choices=(AS_USUAL, ("utc", "World time (UTC)"), ("localtime", "Local time")), hint="Linux expects world time and Windows local time. As usual fits the system that you install.",
              warn=only({"utc": "The clock of a Windows VM is then wrong by some hours.", "localtime": "The clock of a Linux VM is then wrong by some hours, until it asks the internet for the time."})),
            S("newvm.SHARES", "Let Linux keep equal memory of several VMs only once", "check", hint="This only happens when KSM is on in this computer. When it is off, the VM's memory is never shared.",
              warn=lambda on: "" if on else "Several equal VMs together then need more memory."),
            S("newvm.BOOT_MENU", "Boot menu at every start", low=0, high=60, unit="seconds", hint="For how long the BIOS offers it. 0 leaves it out. Under Hardware, Boot Options, each VM can have its own.")])]),
    "running": ("While VMs run", "How long virtual-virtman waits for a VM, and how much it leaves to this computer.", [
        ("Kill All", [
            S("all_off.WAIT", "Force off after", low=5, high=86400, step=5, unit="seconds", hint="How long the VMs have for shutting down.",
              warn=under(60, "Many systems need longer than this. What is forced off loses its unsaved work, and one that is installing updates can be damaged."))]),
        ("Memory", [
            S("core.FOR_UBUNTU", "Leave to this computer", low=0, high=1048576, step=256, unit="MiB", hint="When a VM starts, virtual-virtman asks first if less than this would be left beside all VMs.",
              warn=under(1024, "With so little left, this computer can become very slow and close programs, also VMs.")),
            S("core.STAYS_FREE", "Keep free of what is free now", low=0, high=1048576, step=256, unit="MiB", hint="So that no open program has to be closed for a VM.",
              warn=under(256, "Programs that are open can be closed by Linux when the VM starts.")),
            S("room.LEAST", "Offer a VM no less than", low=64, high=65536, step=64, unit="MiB", hint="When memory is short, virtual-virtman offers to start the VM with less. This is the least that it offers.",
              warn=under(256, "Few systems start with so little."))]),
        ("Waiting", [
            S("patient.LIMIT", "Wait for libvirt", low=0.1, high=60, step=0.1, unit="seconds", hint="How long the window waits for one answer before it says that libvirt is busy.",
              warn=over(5, "The whole window stands still for that long whenever libvirt is busy.")),
            S("terminal.YOUNG", "A VM counts as just started for", low=5, high=3600, step=5, unit="seconds", hint="For that long, the page Terminal waits for the VM's guest agent before it says that there is none."),
            S("terminal.LONG", "Terminal: offer help after", low=1, high=600, unit="seconds", hint="How long the page Terminal waits for an answer before it says what can be done."),
            S("bootlog_pages.SILENT", "Boot messages: silent after", low=1, high=120, unit="seconds", hint="After so long without a word on the serial port, virtual-virtman takes the VM's screen for the more useful one.")]),
        ("Performance", [S("graphs.POINTS", "Values in a curve", low=10, high=3600, step=10, hint="A new one comes at every refresh, which is set under General.")])]),
    "pictures": ("Pictures of VMs", "How often pictures are fetched, and how long virtual-virtman waits for them. " + OPEN_NOW, [
        ("QEMU Screen, as single pictures", [
            S("qemu_screen.FASTEST", "Shortest time between two", low=5, high=2000, step=5, unit="milliseconds", per=0.001, hint="Only for a VM without QEMU's own line, or on another computer.",
              warn=under(20, "This takes much processor time, here and from the VM.")),
            S("qemu_screen.STILL", "Longest time while nothing changes", low=20, high=10000, step=10, unit="milliseconds", per=0.001, warn=over(1000, "A change in the VM then shows late."))]),
        ("QEMU Screen", [
            S("qemu_screen.HOPELESS", "Say that no picture comes after", low=2, high=600, unit="seconds"),
            S("qemu_screen.DOZE", "Rest a hidden screen after", low=1, high=86400, unit="seconds", hint="QEMU then sends no pictures of a VM that you don't see, which saves memory and processor time. Its sound goes on. When you show it again, the present picture is there after a moment.",
              warn=under(3, "Going back and forth between VMs then opens their screens anew each time.")),
            S("qemu_pane.SETTLE", "Change the VM's resolution after", low=0, high=5000, step=50, unit="milliseconds", hint="How long the window has to keep its size before the VM is asked to fit its own.",
              warn=under(100, "The VM then changes its resolution many times while you drag the window's edge, and its picture can go black for moments."))]),
        ("Small pictures in Arrange", [
            S("miniatures.EACH", "A new one every", low=0.2, high=600, step=0.2, unit="seconds", hint="Of a VM on this computer.", warn=under(1, "With many VMs this takes much processor time.")),
            S("miniatures.FAR", "From other computers every", low=0.5, high=3600, step=0.5, unit="seconds", warn=under(3, "Each picture comes over the network."))]),
        ("This computer's own screen", [
            S("desk_cast.FASTEST", "Pictures a second", low=1, high=240, hint="When virtual-virtman shows this computer's own screen.", warn=over(60, "This takes much processor time.")),
            S("desk_pane.REST", "Stop sharing after", low=0, high=3600, unit="seconds", per=1000, hint="When it is out of sight. The desktop shows its sign for a shared screen until then.")]),
        ("Another screen of a VM", [S("more_screens.WAIT", "Wait for it", low=5, high=600, step=5, unit="seconds", hint="How long the VM's display and its helper have to answer.")]),
        ("Screenshots", [
            S("screens.SHOTS", "Folder", "folder", hint="Empty for the desktop's own folder for pictures."),
            S("screens.SHOT_KIND", "Format", "choice", choices=(("png", "PNG"), ("jpeg", "JPEG")), warn=only({"jpeg": "The files are smaller, but small text gets blurred edges."}))])]),
    "bar": ("The bar in full screen", "When the bar at the upper edge comes, and when it goes. The change counts from the next time that a VM goes to full screen.", [
        ("Coming", [
            S("screens.FullScreenTab.NEAR", "Distance from the edge", low=0, high=200, unit="pixels", hint="How near to the upper edge the pointer has to be.",
              warn=over(20, "The bar then also comes when you only want what the VM has at the top of its screen.")),
            S("screens.FullScreenTab.WIDER", "The same below another monitor", low=0, high=200, unit="pixels", hint="Nothing stops the pointer at an edge with a monitor behind it, so this is more."),
            S("screens.Drop.CROSS", "Wait there", low=0, high=5000, step=50, unit="milliseconds", per=0.001, hint="At an edge that leads to another monitor.",
              warn=under(100, "The bar then comes each time that the mouse crosses to the other monitor."))]),
        ("Going", [
            S("screens.Drop.GONE", "Pointer away for", low=0, high=10000, step=50, unit="milliseconds", per=0.001),
            S("screens.Drop.REST", "Pointer beside its buttons for", low=0, high=10000, step=50, unit="milliseconds", per=0.001,
              warn=under(300, "The bar can then go while the mouse is on its way from one button to the next.")),
            S("screens.Drop.WAIT", "Stays after the pointer went through the edge", low=0, high=30, step=0.5, unit="seconds")]),
        ("Movement", [S("screens.FullScreenTab.SLIDE", "Slides for", low=0, high=2000, step=20, unit="milliseconds", hint="0 shows it at once.")])]),
    "labels": ("Labels on screens", "How long the names and numbers stay that virtual-virtman shows on your screens for a moment.", [
        ("Labels", [
            S("identify.SECONDS", "Which screen is this", low=1, high=120, unit="seconds", hint="What Identify and other notes write on a display."),
            S("rounds.LABEL", "Name of the next VM", low=0.5, high=60, step=0.5, unit="seconds", per=1000),
            S("spread.NUMBERS", "Numbers of the monitors", low=1, high=120, unit="seconds")])]),
    "desk": ("The drawing in Arrange", "How the drawing of your monitors behaves under the mouse.", [
        ("Drawing", [
            S("wall.STEPS", "Squares of the grid", low=1, high=64, hint="In the width of one usual monitor. More squares place a monitor more exactly."),
            S("wall_board.NEAR", "Catch a screen from", low=0, high=500, step=5, unit="pixels", hint="How far beside a monitor you can let a screen go so that it still lands on it."),
            S("wall_board.STILL", "A click may move the mouse by", low=0, high=100, unit="pixels", also=("programs_pages",), hint="Beyond this it counts as dragging.",
              warn=under(3, "A hand that shakes a little then drags a monitor when it only wants to click.")),
            S("wall_board.TALL", "Greatest height", low=300, high=2000, step=20, unit="pixels", hint="The drawing never gets higher than this, however wide the window is.")])]),
    "typing": ("Typing into VMs", "How virtual-virtman presses a VM's keys when it types copied text, and what counts as a key that is held.", [
        ("Type the copied text", [
            S("typist.DOWN", "Hold each key for", low=1, high=1000, step=5, unit="milliseconds", warn=over(200, "A key that is held long repeats itself in the VM, so letters come twice.")),
            S("typist.EACH", "One key every", low=1, high=2000, step=5, unit="milliseconds",
              warn=under(40, "A VM that is busy then loses letters, because its keyboard only keeps the last few. In a password you would not see that.")),
            S("typist.LONG", "Ask first from", low=1, high=1000000, step=50, unit="characters", hint="Longer texts take their time, so virtual-virtman asks before it types them.")]),
        ("Next VM", [S("flip.HELD", "A key counts as let go after", low=0.1, high=5, step=0.1, unit="seconds", hint="While it repeats faster than this it is held, and counts once.",
                       warn=under(0.6, "A key that you hold can then race past several VMs."))]),
        ("Edge of a VM's screen", [S("beyond.INSIDE", "Come back inside by", low=0, high=100, unit="pixels", hint="How far from the edge the pointer stands after it came from the VM's other screen.",
                                     warn=under(1, "The next small movement can then lead straight out again."))])]),
    "files": ("Files and image windows", "Small things about disk images and lists.", [
        ("Disk images", [S("image_files.IDLE", "Close an image after", low=5, high=86400, step=5, unit="seconds", hint="When you look into a disk image and then leave it alone. Until then its file is in use.")]),
        ("Windows' Hyper-V updates", [S("hyperv_updates.OLD", "Call the list old after", low=1, high=3650, unit="days")])]),
    "network": ("Finding and reaching computers", "How the button Connect looks for computers, and how patient it is. MeshCentral has its own page.", [
        ("Looking for computers", [
            S("network_scan.MOST", "Addresses to try in one network", low=1, high=65536, step=256, hint="A larger network is not searched as a whole.",
              warn=over(1024, "In a company, trying so many addresses can look like an attack, and it takes several minutes.")),
            S("network_scan.PATIENCE", "Wait for each address", low=0.1, high=30, step=0.1, unit="seconds", warn=under(0.3, "Computers on Wi-Fi can then be missed."))]),
        ("Connecting", [
            S("connect_pages.CLOSES", "Leave a finished step on the screen for", low=0, high=60, step=0.5, unit="seconds", per=1000),
            S("connect.KEY_REST", "Try a refused key again after", low=0, high=86400, step=10, unit="seconds", warn=under(30, "Some computers shut out who knocks too often.")),
            S("own_screens.PATIENCE", "Another computer's own screen: wait for", low=1, high=300, unit="seconds", hint="For each answer while virtual-virtman signs in there.")]),
        ("Ports of new VMs", [S("core.FIRST_PORT", "First port for VNC", low=1024, high=65000, hint="At 5900, each VM gets a free one at each start. With another number, each new VM keeps the first free one from there on.",
                                warn=lambda n: "Linux gives the ports from 32768 on to any program that asks. A VM can't start while its port is taken." if n >= 32768 else
                                "Port 5950 is the usual one for this computer's own screen, so the two can get in each other's way." if 5930 < n <= 5950 else "")])]),
    "mesh": ("Connection to MeshCentral", "When a MeshCentral server counts as gone, and how often it is asked. A server that is connected already takes the new values as it goes on.", [
        ("Connection", [
            S("mesh.PATIENCE", "Wait for an answer", low=1, high=600, unit="seconds"),
            S("mesh.ASK", "Ask whether it is still there every", low=1, high=600, unit="seconds", warn=over(50, "Many proxies cut a connection on which nothing is said for a minute.")),
            S("mesh.GONE", "Count it as gone after", low=2, high=3600, unit="seconds", hint="Without a word from it. This has to be more than the time above.",
              warn=under(10, "A short pause of the network then ends the connection, and open screens with it.")),
            S("mesh.LATER", "Sign in again after a refusal", low=10, high=86400, step=10, unit="seconds", warn=under(120, "The server can shut out your address when it is asked too often."))]),
        ("List of computers", [S("mesh.FRESH", "Fetch the whole list every", low=10, high=86400, step=10, unit="seconds", hint="Changes come by themselves. This is only in case that one got lost.")])]),
    "sound": ("Sound test", "What the sound test of Find what's wrong plays, and when it finds a fault.", [
        ("Test", [
            S("sound_test.LOUDEST", "Volume of the test sound", low=1, high=100, unit="percent", per=327.67, warn=over(50, "This is loud. With headphones it can hurt your ears.")),
            S("listen.FAULTY", "Breaks in a second that count as a fault", low=0.1, high=100, step=0.1, hint="Music itself can have one in some seconds."),
            S("listen.LONGEST", "Listen for at most", low=10, high=3600, step=10, unit="seconds")])]),
    "ai": ("How the AI works", "The model runs on this computer only. More of anything makes it slower. The change counts from the next question.", [
        ("Memory", [
            S("assistant.IDLE", "Give its memory back after", low=1, high=1440, unit="minutes", per=60, hint="When nobody asks it anything. The first question after that takes longer. A VM that starts gets the memory at once."),
            S("assistant.CONTEXT", "Keeps in mind", low=1024, high=262144, step=1024, unit="tokens", hint="A token is about three quarters of a word.",
              warn=lambda n: "What virtual-virtman tells it about this computer may not fit any more, and then it gives no answer." if n < 6144 else "This takes much more memory." if n > 16384 else "")]),
        ("Answers", [
            S("assistant.LENGTH", "Longest answer", low=50, high=16384, step=50, unit="tokens", warn=under(500, "An answer that is cut off can't be used, and virtual-virtman then says that it was not usable.")),
            S("assistant.FREEDOM", "Freedom", low=0, high=2, step=0.1, hint="0 always takes the likeliest word, so the same question gets the same answer.", warn=over(0.5, "It then makes more things up, also when it changes a new VM for you.")),
            S("assistant.THREADS", "Processor threads", low=0, high=1024, hint="0 is one for each real processor core, which is the fastest on most computers."),
            S("advice.KEPT", "Questions kept for each VM", low=1, high=10000, step=10)])]),
    "dos": ("Screen of DOSBox machines", "The change counts for a machine from its next start.", [
        ("Screen in memory", [
            S("dosbox.WIDE", "Width", low=640, high=7680, step=160, unit="pixels", hint="DOSBox' window is never larger than this.", warn=under(1280, "Small DOS pictures can then not be shown at twice their size.")),
            S("dosbox.HIGH", "Height", low=480, high=4320, step=120, unit="pixels", warn=under(960, "Small DOS pictures can then not be shown at twice their size."))]),
        ("List of machines", [S("dos_list.WAIT", "Show a machine's screen after", low=0, high=5000, step=50, unit="milliseconds", hint="After a click in the list.",
                                warn=under(200, "The first click of a double click then already opens the screen."))])]),
    "look": ("Colours and sizes", "How virtual-virtman looks. The text size itself is under General.", [
        ("Colours", [
            S("look.BLUE", "Names of VMs that are off", "colour", hint="virtual-virtman makes it a little darker or lighter where it would be hard to read."),
            S("look.RED", "The highlighted line on a running VM", "colour"),
            S("look.LEAST", "Contrast of text", low=1, high=21, step=0.5, hint="How much text stands out from what is behind it. 21 is black on white. 7 is the strictest rule for web pages.",
              warn=under(4.5, "Pale text can then be hard to read."))]),
        ("Sizes", [
            S("look.STEP", "Points for one text size", low=0.5, high=6, step=0.5, hint="How much Ctrl and + adds.", warn=over(3, "The text can become so large that pages no longer fit. Ctrl and 0 goes back to the usual size.")),
            S("look.SMALLEST", "Smallest text in a small window", low=30, high=100, step=5, unit="%", per=0.01, hint="Of the chosen text size. 100 % never makes text smaller in a small window. Columns and buttons fold away there instead.",
              warn=under(70, "Text can then be too small to read.")),
            S("look.LARGEST", "Largest text in a large window", low=100, high=300, step=5, unit="%", per=0.01, hint="Of the text size under General. 100 % never makes text larger by itself.",
              warn=over(200, "The text can become so large that little fits on a page.")),
            S("look.DOTS", "Largest text for small dots", low=100, high=300, step=5, unit="%", per=0.01,
              hint="On a monitor with very small dots that the desktop does not enlarge itself, text can grow up to this. With 100 % it stays like that of other programs.",
              warn=over(100, "virtual-virtman's text can then be much larger than that of the programs beside it.")),
            S("look.LEAST_CHARS", "Narrowest list", low=5, high=80, unit="characters", also=("menu",), hint="A list never gets narrower than this when you drag its border.",
              warn=lambda n: "Names can then no longer be told apart." if n < 12 else "In a small window the lists can then leave too little room for the page." if n > 40 else ""),
            S("ui.SIDE", "Space beside the text of a line", low=0, high=60, unit="pixels", also=("menu", "look", "vm_hardware_add", "vm_hardware_pages"), later=True),
            S("ui.GAP", "Border around the lists and the page", low=0, high=40, unit="pixels", also=("menu", "look", "folding"), later=True),
            S("look.REACH", "Depth of the cutouts", low=0, high=30, unit="pixels", hint="How far the shadow of the edge falls into every list and into the window's large part. 0 is flat."),
            S("look.DARKNESS", "Darkness of the cutouts", low=0, high=250, step=10, unit="%", per=0.01, hint="How dark that shadow and the edge are. More makes them stand out more."),
            S("ui.ABOVE", "Space above and below it", low=0, high=40, unit="pixels", also=("menu", "vm_hardware_add", "vm_hardware_pages"), later=True),
            S("ui.LINES", "Height of a line", low=80, high=250, step=5, unit="%", per=0.01, later=True, hint="How far apart the lines of one text are, in percent of the size of its letters. It is the same in every font.",
              warn=under(100, "Letters of two lines can then touch each other.")),
            S("ui.BETWEEN", "Space between the parts of a page", low=0, high=60, unit="pixels", also=('boot_files', 'cards', 'compare', 'draft', 'far_pages', 'image_pages', 'lend_pages', 'media_pages', 'menu', 'networks', 'overview', 'picture', 'programs_pages', 'screens', 'sound_pages', 'speed_pages', 'start_program', 'typist', 'vm_hardware_pages', 'vm_pages', 'wall_pages'), later=True),
            S("ui.NAMES", "Letters in the name of a field", low=8, high=80, later=True, hint="A longer name on a page takes a second line, so that there is less empty space beside the short ones."),
            S("ui.EDGE", "Space around a page", low=0, high=80, unit="pixels", also=('advice', 'ai_room', 'cards', 'draft', 'menu', 'overview', 'vm_pages'), later=True),
            S("menu.UNDER_FROM", "VM's details under a page from", low=0, high=4000, step=50, unit="pixels", hint="The pages of Settings and Networking show the chosen VM's details below them only where there is this much height for both. 0 always shows them."),
            S("folding.ROOM", "Least width of a page beside the lists", low=0, high=200, unit="letters", hint="Where a page would get less, the lists beside it fold away, and buttons in the title bar bring them back. 0 never folds them."),
            S("folding.LOW", "Least height for all buttons", low=0, high=200, unit="letters", hint="In a lower window, the buttons below the list fold into one, and in a remote session most of those below the screen. 0 never folds them.")])]),
    "program": ("Notes, the back arrow and the log", "Small things about virtual-virtman itself.", [
        ("Notes", [S("notebook_pages.WAIT", "Save after", low=0.1, high=60, step=0.1, unit="seconds", per=1000, hint="So long after the last letter.", warn=over(10, "What you typed last is lost if this computer crashes before that."))]),
        ("Back arrow", [S("trail.LONGEST", "Pages that it remembers", low=1, high=10000, step=10)]),
        ("Log for the Debug report", [
            S("debug.LOG_SIZE", "Largest log file", low=1, high=1024, unit="MB", later=True),
            S("debug.LOG_KEPT", "Older ones to keep", low=0, high=100, later=True, warn=under(1, "With none, the log file is never cut and grows without end.")),
            S("screen_report.BUTTON", "Button Debug in the title bar", "check", later=True, hint="One press copies a report about the open screen."),
            S("debug.SHORT", "Note a stop of the window from", low=0.3, high=60, step=0.1, unit="seconds", hint="When the window stood still for longer than this, the log says so.",
              warn=under(0.5, "The log then fills up with short stops that nobody notices."))])]),
}


def every():
    """All settings, one by one."""
    for _title, _why, parts in GROUPS.values():
        for _heading, settings in parts:
            yield from settings


def places(s):
    """[(the module or class, the name in it)] of a setting: where the name belongs, and the copies in other modules."""
    module, *inside, name = s.name.split(".")
    where = importlib.import_module(f".{module}", __package__)
    for x in inside:
        where = getattr(where, x)
    return [(where, name), *((importlib.import_module(f".{m}", __package__), name) for m in s.also)]


def found(s):
    """The value that a setting has now, as the code has it. The first look also notes the usual one, so it has to come before any change."""
    where, name = places(s)[0]
    now = getattr(where, name)
    if s.usual is None:
        s.usual = now
    return now


def fits(s, value):
    """Whether a value from the file can be used. The file can be edited by hand or come from another version, and a word in place of a number would stop the program somewhere far away."""
    if s.kind == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool) and s.low * s.per <= value * 1.000001 and value <= s.high * s.per * 1.000001
    if s.kind == "choice":
        return value in [v for v, _words in s.choices]
    if s.kind == "check":
        return isinstance(value, bool)
    if s.kind == "colour":
        return isinstance(value, (list, tuple)) and len(value) == 3 and all(isinstance(x, (int, float)) and not isinstance(x, bool) and 0 <= x <= 1 for x in value)
    return isinstance(value, str)


def shown(s, value):
    """A value of the code as the person sees it."""
    return round(value / s.per, 3) if s.kind == "number" else value


def digits(s):
    """How many digits after the point a number has in its field. They follow from the step."""
    return len(f"{s.step:g}".partition(".")[2])


def is_usual(s, chosen):
    """Whether what a control gives is the usual value. GTK rounds a colour a tiny bit, and a field shows a number only as fine as its step, so values that look the same there are the same."""
    usual = shown(s, s.usual)
    if s.kind == "colour":
        return all(abs(a - b) < 1 / 512 for a, b in zip(chosen, usual))
    return round(chosen, digits(s)) == round(usual, digits(s)) if s.kind == "number" else chosen == usual


def meant(s, value):
    """The opposite: what the person chose, as the code wants it. A whole number stays one, because some of GTK's and libvirt's functions take no other."""
    if s.kind != "number":
        return tuple(value) if s.kind == "colour" else value
    exact = round(value * s.per, 6)
    return round(exact) if isinstance(s.usual, int) and float(s.step * s.per).is_integer() else exact


def put(s, value):
    """Let a setting have this value from now on, in this program."""
    found(s)
    for where, name in places(s):
        setattr(where, name, tuple(value) if s.kind == "colour" else value)


def apply(tuned):
    """Put the person's values into their modules, and the usual ones into all others. tuned: what the file has. What can't be used is left out, and the log says so."""
    tuned = tuned if isinstance(tuned, dict) else {}
    for s in every():
        if s.name not in tuned and not ahead.was_read(s.name.split(".")[0]):
            continue                            # nobody has read that file yet, so everything in it is as usual
        now = found(s)
        value = tuned.get(s.name, s.usual)
        if not fits(s, value) and s.name in tuned:
            log.warning("The setting %s can't be %r, so it stays as usual", s.name, value)
            value = s.usual
        if value != now:
            put(s, value)


def changed(tuned, group):
    """How many settings of a page are not as usual."""
    return sum(s.name in tuned for _heading, settings in GROUPS[group][2] for s in settings)


def words(s, value):
    """A value in words, for "Usually 300 seconds"."""
    if s.kind == "choice":
        return dict(s.choices).get(value, str(value))
    if s.kind == "check":
        return "on" if value else "off"
    if s.kind == "number":
        n = round(shown(s, value), digits(s))
        one = s.unit[:-1] if n == 1 and s.unit.endswith("s") and s.unit != "pixels" else "pixel" if n == 1 and s.unit == "pixels" else s.unit
        return f"{n:g}" + (f" {one}" if one else "")
    return ""
