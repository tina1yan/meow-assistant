"""Existing-theme health-only record widgets; no gameplay or damage synthesis."""
from datetime import datetime
from PySide6.QtCore import Qt, QPointF, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QWidget, QVBoxLayout, QLabel, QTableWidgetItem, QHeaderView, QAbstractItemView, QPushButton
from yylogs.chart_paint import SeriesPath, cursor_pen, grid_pen, paint_cursor_marker, paint_series
from yylogs.ui_theme import DataTable, Surface, widget_theme


def label(text):
    w=QLabel(text);w.setWordWrap(True);w.setTextFormat(Qt.PlainText);return w


class HealthPlot(QWidget):
    cursorChanged = Signal(float)

    def __init__(self):
        super().__init__();self.points=[];self.cursor=None;self.setMouseTracking(True);self.setMinimumHeight(180)
        self.setAccessibleName("Boss血量采样曲线；可展开采样数值表；不是伤害曲线")
    def set_points(self,points):
        self.points=points;self.cursor=None;self.update()
    def set_cursor(self, elapsed):
        if self.cursor == elapsed:
            return
        self.cursor = elapsed
        self.update()
    def paintEvent(self,event):
        painter=QPainter(self);painter.setRenderHint(QPainter.Antialiasing)
        p=widget_theme(self);foreground=QColor(p['text']);grid=grid_pen(p)
        left,top,right,bottom=66.,24.,float(self.width()-22),float(self.height()-32)
        if not self.points or right<=left:return
        maximum=self.points[0]["hp_max"];duration=max(1,self.points[-1]["elapsed"])
        xy=lambda p:QPointF(left+p["elapsed"]/duration*(right-left),bottom-p["hp"]/maximum*(bottom-top))
        painter.setPen(grid)
        for frac in (0,.5,1):
            y=bottom-frac*(bottom-top);painter.drawLine(QPointF(left,y),QPointF(right,y))
            painter.setPen(foreground);painter.drawText(2,int(y+5),f"{frac*100:.0f}%");painter.setPen(grid)
        series=SeriesPath(bottom)
        series.add(xy(self.points[0]))
        markers=[xy(p) for p in self.points]
        for prior,current in zip(self.points,self.points[1:]):
            # Do not draw through missing observation intervals; steps are polls,
            # not interpolated hit events or a damage-per-second curve.
            if 0<current["elapsed"]-prior["elapsed"]<=2.5:
                a,b=xy(prior),xy(current);corner=QPointF(b.x(),a.y())
                series.add(corner);series.add(b)
            else:
                series.add(xy(current),connect=False)
        paint_series(painter,series,p['hp'],top,bottom,markers)
        if self.cursor is not None:
            elapsed=min(duration,max(0.0,float(self.cursor)))
            x=left+elapsed/duration*(right-left)
            locator=QColor(p['muted']);locator.setAlpha(175)
            painter.setPen(cursor_pen(locator))
            painter.drawLine(QPointF(x,top),QPointF(x,bottom))
            prior = next(
                (row for row in reversed(self.points)
                 if row["elapsed"] <= elapsed),
                self.points[0],
            )
            marker = QPointF(x, xy(prior).y())
            paint_cursor_marker(painter, marker, p['hp'], p['panel'])
        painter.setPen(foreground);painter.drawText(int(left),15,"Boss 血量 · 采样阶梯线（不是 DPS）")
        painter.drawText(int(left),int(bottom+23),"0 s · 开怪前采样")
        painter.drawText(max(int(left+150),int(right-125)),int(bottom+23),f"{duration:.2f} s · 首次死亡状态")
    def mouseMoveEvent(self,event):
        if not self.points:
            return
        left, right = 66., float(self.width()-22)
        if left <= event.position().x() <= right:
            duration=max(1,self.points[-1]["elapsed"])
            time=(event.position().x()-left)/max(1.0,right-left)*duration
            self.set_cursor(time)
            self.cursorChanged.emit(time)
        super().mouseMoveEvent(event)
    def leaveEvent(self,event):
        self.set_cursor(None)
        super().leaveEvent(event)


class HealthRecordView(QWidget):
    def __init__(self):
        super().__init__();self.record=None
        box=QVBoxLayout(self);box.setContentsMargins(0,0,0,0);box.setSpacing(10)
        self.details=label("");self.details.setTextInteractionFlags(Qt.TextSelectableByMouse);box.addWidget(self.details)
        card=Surface(padding=10);box.addWidget(card);self.plot=HealthPlot();card.box.addWidget(self.plot)
        self.toggle=QPushButton("展开采样明细");self.toggle.setCheckable(True);self.toggle.setMinimumHeight(36)
        self.toggle.setAccessibleName("展开或收起本场Boss血量采样数值表")
        self.toggle.toggled.connect(self.toggle_table);box.addWidget(self.toggle)
        self.table=DataTable(0,5);self.table.setHorizontalHeaderLabels(["采样时间（本地）","相对时间","Boss 血量","血量比例","死亡状态"])
        self.table.align_columns(numbers=(1,2,3))
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers);self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.verticalHeader().hide();self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(0,QHeaderView.Stretch)
        self.table.setMinimumHeight(190);self.table.setVisible(False);box.addWidget(self.table)
    def toggle_table(self,visible):
        self.table.setVisible(visible);self.toggle.setText("收起采样明细" if visible else "展开采样明细")
    def set_record(self,record):
        self.record=record;state=record["state"];start=state["start"];end=state["end"]
        clock=lambda s:datetime.fromisoformat(s).strftime("%H:%M:%S.%f")[:-3]
        self.details.setText(
            f"{datetime.fromisoformat(start['upper']).strftime('%Y-%m-%d')} · 副本 SID {state['dungeon_sid']}（名称未解析） · 账号 {state['account']}（用户提供）\n"
            f"开怪：{clock(start['lower'])}–{clock(start['upper'])}    死亡状态：{clock(end['lower'])}–{clock(end['upper'])}\n"
            f"观察时长：{record['duration_lower']:.2f}–{record['duration_upper']:.2f} 秒 · 本地采样区间，非精确事件时间\n"
            f"最大血量：{state['health_max']:,.1f} → 0 · 死亡属性连续 {record['dead_samples']} 帧一致\n"
            f"Boss 实体：{state['target_id']}\n"
            "实采数据离线回放；不是正在采集，也不代表整个副本通关。")
        self.plot.set_points(record["plot_points"])
        self.table.setRowCount(len(record["points"]))
        for row,p in enumerate(record["points"]):
            values=[clock(p["timestamp"]),f"{p['elapsed']:.3f} s",f"{p['hp']:,.1f}",f"{p['hp']/p['hp_max']*100:.1f}%",
                    "1 · 已观测死亡属性" if p["dead_state"]==1 else "未观测（不当作 0）"]
            for col,value in enumerate(values):
                item=QTableWidgetItem(value);item.setToolTip(p["timestamp"]);self.table.setItem(row,col,item)
                if col in (1,2,3):item.setTextAlignment(Qt.AlignRight|Qt.AlignVCenter)
