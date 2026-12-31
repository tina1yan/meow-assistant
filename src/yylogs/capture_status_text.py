"""Describe the source of data and the actual current operation."""
def failure_reason(value):
    return str(value)[:180]
def capture_status_text(state):
    return state.get('message') or {'recording':'读取中','preparing':'正在准备','stopping':'收尾中','failed':'读取中断','saved':'已停止'}.get(state.get('state'),'未读取')
