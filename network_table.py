"""Sortable tables with real, keyboard-accessible per-row buttons."""
import tkinter as tk
from tkinter import ttk


class NetworkTable(ttk.Treeview):
    NUMERIC = {'rank', 'signal', 'loss', 'latency', 'jitter', 'score'}

    def __init__(self, parent, **options):
        super().__init__(parent, **options)
        self.sort_state = None
        self.titles = {}
        self.row_buttons = {}
        self.pending_layout = None
        self.on_connect = None
        self.sort_dirty = True
        self.action_rows = set()
        for event in ('<Configure>', '<Map>', '<ButtonRelease-1>'):
            self.bind(event, lambda event: self.schedule_layout(), add='+')
        self.bind('<Destroy>', self._cleanup, add='+')

    def _cleanup(self, event):
        if event.widget is self and self.pending_layout:
            self.after_cancel(self.pending_layout)
            self.pending_layout = None

    def sortable_heading(self, key, title):
        self.titles[key] = title
        self.heading(key, text=title, command=(lambda: self.toggle_sort(key)) if key != 'connect' else '')

    def toggle_sort(self, column):
        reverse = not self.sort_state[1] if self.sort_state and self.sort_state[0] == column else column in self.NUMERIC
        self.sort_state = (column, reverse)
        self.apply_sort()
        self.schedule_layout()

    def sort_value(self, ident, column):
        value = str(self.set(ident, column))
        if column in self.NUMERIC:
            try: return float(value.rstrip('%'))
            except ValueError: return None
        if column == 'pick': return int(value == '☑')
        if column == 'security':
            return 0 if value == '开放' else 1 if ('密码' in value or '认证' in value) else None
        return value.casefold()

    def apply_sort(self):
        self.sort_dirty = False
        if self.sort_state:
            column, reverse = self.sort_state
            items = self.get_children()
            values = {iid: self.sort_value(iid, column) for iid in items}
            known = [iid for iid in items if values[iid] is not None]
            unknown = [iid for iid in items if values[iid] is None]
            ordered = sorted(known, key=values.get, reverse=reverse)+unknown
            for index, iid in enumerate(ordered): self.move(iid, '', index)
            for key, title in self.titles.items():
                self.heading(key, text=title+(' ▼' if reverse else ' ▲') if key == column else title)
        for index, iid in enumerate(self.get_children()):
            tags = [tag for tag in self.item(iid, 'tags') if tag != 'stripe']
            if index % 2 and not any(tag in tags for tag in ('best','connected')): tags.append('stripe')
            self.item(iid, tags=tags)

    def schedule_layout(self):
        if not self.pending_layout:
            self.pending_layout = self.after_idle(self._layout)

    def insert(self, *args, **kwargs):
        values = list(kwargs.get('values', ()))
        actionable = bool(values and values[-1])
        if values:
            values[-1] = ''
            kwargs['values'] = values
        result = super().insert(*args, **kwargs)
        if actionable: self.action_rows.add(result)
        self.sort_dirty = True
        self.schedule_layout()
        return result

    def delete(self, *items):
        # Destroy immediately so a held press cannot activate a replacement row.
        for button in self.row_buttons.values(): button.destroy()
        self.row_buttons.clear()
        self.action_rows.difference_update(items)
        self.sort_dirty = True
        result = super().delete(*items)
        self.schedule_layout()
        return result

    def _layout(self):
        self.pending_layout = None
        if not self.winfo_exists(): return
        if self.sort_dirty: self.apply_sort()
        visible = set()
        if self.winfo_ismapped() and self.on_connect:
            for iid in self.get_children():
                if iid not in self.action_rows: continue
                box = self.bbox(iid, 'connect')
                if not box: continue
                x,y,w,h = box
                if x < 0 or x+w > self.winfo_width() or y+h > self.winfo_height(): continue
                if self.identify_region(x+2,y+2) != 'cell': continue
                visible.add(iid)
                button = self.row_buttons.get(iid)
                if button is None:
                    button = ttk.Button(self, text='连接', style='Row.TButton', takefocus=True,
                                        command=lambda ident=iid: self.on_connect(self, ident))
                    self.row_buttons[iid] = button
                button.place(x=x+5,y=y+5,width=max(1,w-10),height=max(1,h-10))
        for iid in set(self.row_buttons)-visible:
            self.row_buttons.pop(iid).destroy()
