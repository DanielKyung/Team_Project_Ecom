"""콘텐츠 생성 Agent — 기존 기획전 조건·승인 흐름을 유지하면서 소구점, 카피, 고객군별 문구, 페이지 시안을 생성·수정합니다."""

# 기존 워크플로에서 호출하는 로컬 Tool 목록 (LLM에는 연결하지 않음).
from agent_system.agents.local_workflow import execute_tool, freeze_tools, workflow_tool

WORKFLOW_TOOLS = freeze_tools({
    'build_summary': ('agent_system.tools.content.selling_point_tools', 'build_summary'),
    'build_selling_point_evidence': ('agent_system.tools.content.selling_point_tools', 'build_selling_point_evidence'),
    'generate_candidates': ('agent_system.tools.content.copy_tools', 'generate_candidates'),
    'regenerate_copy': ('agent_system.tools.content.copy_revision_tools', 'regenerate_copy'),
    'replay_copy_step': ('agent_system.tools.content.copy_revision_tools', 'replay_copy_step'),
    'create_initial_preview': ('agent_system.tools.content.page_preview_tools', 'create_initial_preview'),
    'revise_preview': ('agent_system.tools.content.page_preview_tools', 'revise_preview'),
    'regenerate_preview': ('agent_system.tools.content.page_preview_tools', 'regenerate_preview'),
    'undo_preview': ('agent_system.tools.content.page_preview_tools', 'undo_preview'),
    'render_preview_image': ('agent_system.tools.content.page_preview_tools', 'render_preview_image'),
    'handle_segment_copy': ('agent_system.tools.content.segment_copy_tools', 'handle'),
    'handle_final_page': ('agent_system.tools.content.page_render_tools', 'handle'),
    'handle_final_page_button': ('agent_system.tools.content.page_render_tools', 'handle_button'),
})

def run(action, /, *args, **kwargs):
    """기존 워크플로의 조건 검사 이후 선택된 Tool을 실행한다."""
    return execute_tool(WORKFLOW_TOOLS, action, *args, **kwargs)

build_summary = workflow_tool('content_generation', 'build_summary')
build_selling_point_evidence = workflow_tool('content_generation', 'build_selling_point_evidence')
generate_candidates = workflow_tool('content_generation', 'generate_candidates')
regenerate_copy = workflow_tool('content_generation', 'regenerate_copy')
replay_copy_step = workflow_tool('content_generation', 'replay_copy_step')
create_initial_preview = workflow_tool('content_generation', 'create_initial_preview')
revise_preview = workflow_tool('content_generation', 'revise_preview')
regenerate_preview = workflow_tool('content_generation', 'regenerate_preview')
undo_preview = workflow_tool('content_generation', 'undo_preview')
render_preview_image = workflow_tool('content_generation', 'render_preview_image')
handle_segment_copy = workflow_tool('content_generation', 'handle_segment_copy')
handle_final_page = workflow_tool('content_generation', 'handle_final_page')
handle_final_page_button = workflow_tool('content_generation', 'handle_final_page_button')
