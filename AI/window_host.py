from settings_mo import read as options
_OPTS=options()
"""Windows geometry and foreground handling for the team panel. No input injection."""
import ctypes as ct
from ctypes import wintypes as wt
import sys

def user():
    return ct.windll.user32

def dpi_aware():
    if sys.platform=='win32':
        try:
            user().SetProcessDpiAwarenessContext(ct.c_void_p(-4))
        except AttributeError:
            user().SetProcessDPIAware()

def rectangle(hwnd):
    r=wt.RECT()
    user().GetClientRect(hwnd,ct.byref(r))
    origin=wt.POINT()
    user().ClientToScreen(hwnd,ct.byref(origin))
    return origin.x,origin.y,r.right,r.bottom

def composition_active():
    if sys.platform!='win32':
        return False
    imm=ct.windll.imm32
    user().GetFocus.restype=wt.HWND
    hwnd=user().GetFocus()
    imm.ImmGetContext.restype=wt.HANDLE
    h=imm.ImmGetContext(wt.HWND(hwnd))
    if h:
        try:
            return imm.ImmGetCompositionStringW(wt.HANDLE(h),8,None,0)>0
        finally:
            imm.ImmReleaseContext(wt.HWND(hwnd),wt.HANDLE(h))
    return False

def bounds(rect,offset,size):
    x,y,w,h=rect
    width,height=min(size[0],w),min(size[1],h)
    return x+min(max(0,offset[0]),w-width),y+min(max(0,offset[1]),h-height),width,height

class Host:
    def __init__(self,root,pid):
        self.root=root
        self.pid=pid
        self.game=None
        self.visible=False
        self.current=None
        self.pressed=False
        u=user()
        u.GetForegroundWindow.restype=wt.HWND
        u.GetAncestor.restype=wt.HWND
        u.GetWindowLongW.restype=ct.c_long
        u.SetWindowPos.argtypes=[wt.HWND,wt.HWND,ct.c_int,ct.c_int,ct.c_int,ct.c_int,wt.UINT]
        root.update_idletasks()
        self.hwnd=u.GetAncestor(wt.HWND(root.winfo_id()),2)
        self.rect=(0,0,0,0)

    def show(self,geo):
        u=user()
        if self.current==geo and self.visible:
            return
        if not self.visible:
            # Suppress activation only while mapping; explicit clicks must allow typing.
            hwnd=wt.HWND(self.hwnd)
            previous=u.GetWindowLongW(hwnd,-20)
            u.SetWindowLongW(hwnd,-20,previous|0x08000000|0x80)
            self.root.deiconify()
            self.root.update_idletasks()
            u.ShowWindow(hwnd,4)
            u.SetWindowLongW(hwnd,-20,previous|0x80)
            self.visible=True
        u.SetWindowPos(self.hwnd,wt.HWND(-1),*geo,0x0010|0x0040)
        self.current=geo

    def poll(self,offset,size):
        u=user()
        fg=u.GetForegroundWindow()
        pid=wt.DWORD()
        if fg:
            u.GetWindowThreadProcessId(wt.HWND(fg),ct.byref(pid))
        if pid.value==self.pid:
            self.game=fg
        if (not self.game or (fg!=self.game and fg!=self.hwnd) or
                not u.IsWindow(wt.HWND(self.game)) or u.IsIconic(wt.HWND(self.game))):
            if self.visible:
                self.root.withdraw()
                self.visible=False
            self.pressed=False
            return False
        self.rect=rectangle(wt.HWND(self.game))
        if min(self.rect[2:])<100:
            return False
        self.show(bounds(self.rect,offset,size))
        # Only examine this chord while our game/panel is in the foreground.
        down=bool(u.GetAsyncKeyState(0x11)&u.GetAsyncKeyState(0x6f+int(_OPTS['hotkey'][6:]))&0x8000)
        toggle=down and not self.pressed
        self.pressed=down
        return toggle

    def focus_chat(self):
        user().SetForegroundWindow(wt.HWND(self.hwnd))

    def focus_game(self):
        if self.game and user().IsWindow(wt.HWND(self.game)):
            user().SetForegroundWindow(wt.HWND(self.game))
