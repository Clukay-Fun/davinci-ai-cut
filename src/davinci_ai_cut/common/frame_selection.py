"""封面与成片检查共用的 FFmpeg 显示帧选择表达式。"""


def frame_selector(indices: list[int]) -> str:
    """用平衡分支限制 FFmpeg 表达式深度，避免长片逐项相加触及解析限制。"""
    if len(indices) <= 8:
        return "+".join(f"eq(n,{i})" for i in indices)
    mid = len(indices) // 2
    return (
        f"if(lt(n,{indices[mid]}),{frame_selector(indices[:mid])},{frame_selector(indices[mid:])})"
    )
