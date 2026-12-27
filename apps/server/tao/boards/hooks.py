"""看板模块的启动登记：向 ``common.access`` 注册取数前的页面访问检查。"""

from tao.boards.models import Board, BoardDraft, BoardVersion, VersionDataBinding
from tao.common import access
from tao.common.access import AccessContext, Granted
from tao.common.errors import Problem
from tao.sources.models import DataSource

_FILE_KINDS = ("excel", "csv")


def check_board(ctx: AccessContext) -> Granted:
    """取数前的第 2 步页面检查：归属、未归档、版本归属与文件数据绑定状态。

    - 登录用户和助手要求是看板当前所有者，否则统一返回 404 不透露存在性。
    - ``actor="system"`` 用于换文件前的后台试算，按看板当前所有者授权检查，且放行已解除绑定态以便重新试算。
    """
    board_id = ctx.board_id
    version: BoardVersion | None = None
    if ctx.version_id is not None:
        version = BoardVersion.objects.filter(id=ctx.version_id).first()
        if version is None:
            raise Problem("NOT_FOUND")
        if board_id is not None and version.board_id != board_id:
            raise Problem("NOT_FOUND")
        board_id = version.board_id

    if board_id is None:
        raise Problem("NOT_FOUND")

    board = Board.objects.filter(id=board_id).first()
    if board is None:
        raise Problem("NOT_FOUND")

    if ctx.actor != "system":
        if ctx.user_id is None or board.owner_id != ctx.user_id:
            raise Problem("NOT_FOUND")

    if board.archived_at is not None:
        raise Problem("BOARD_ARCHIVED")

    if ctx.actor != "system":
        if version is not None:
            binding = VersionDataBinding.objects.filter(version_id=version.id).first()
            if binding is not None and (
                binding.state == "detached" or binding.file_version_id is None
            ):
                raise Problem("DATA_DETACHED")
        else:
            source_kind = (
                DataSource.objects.filter(id=board.source_id).values_list("kind", flat=True).first()
            )
            if source_kind in _FILE_KINDS:
                draft_fv = (
                    BoardDraft.objects.filter(board_id=board.id)
                    .values_list("file_version_id", flat=True)
                    .first()
                )
                if draft_fv is None:
                    raise Problem("DATA_DETACHED")

    return Granted(owner_id=board.owner_id, allow_detail=True)


def register() -> None:
    """登记取数前的看板与版本访问检查。"""
    access.register("board", check_board)
