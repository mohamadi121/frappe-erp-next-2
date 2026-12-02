"""Canvas layout math for workflow stages (mirrors the Flutter designer)."""

# Mirror of the Flutter canvas default layout (workflow_graph_canvas.dart _position):
# an unpositioned stage is drawn at (DEFAULT_COLUMN_X, DEFAULT_TOP_Y + sequence * ROW_STEP).
DEFAULT_COLUMN_X = 155
DEFAULT_TOP_Y = 40
ROW_STEP = 175


def effective_stage_position(position_x, position_y, sequence_no):
    """The point the canvas actually draws a stage at.

    A stage with user-set coordinates (either one non-zero) is drawn there;
    otherwise the default column layout applies. ``None`` counts as 0.
    """
    x = float(position_x or 0)
    y = float(position_y or 0)
    if x or y:
        return (x, y)
    return (float(DEFAULT_COLUMN_X), float(DEFAULT_TOP_Y) + int(sequence_no or 0) * ROW_STEP)


def new_stage_position_below(previous_position_x, previous_position_y, previous_sequence_no):
    """Where a stage added right after `previous` must be stored: same column, one row below."""
    x, y = effective_stage_position(previous_position_x, previous_position_y, previous_sequence_no)
    return (x, y + ROW_STEP)
