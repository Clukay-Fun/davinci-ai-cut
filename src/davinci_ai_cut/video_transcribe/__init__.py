"""
描述: video_transcribe 模块公共导出入口。
主要功能:
    - 导出核心配置、数据结构、校验辅助函数及转录主入口。
"""

# region 模块导出

from davinci_ai_cut.video_transcribe.models import (
    SCHEMA_VERSION,
    AudioInfo,
    ChunkRecord,
    CoverageInfo,
    EngineInfo,
    SourceFileSnapshot,
    SourceInfo,
    SpeechRegion,
    TimeMapping,
    TokenRecord,
    TranscribeConfig,
    TranscriptResult,
    TranscriptUnusableError,
    UsabilityInfo,
    format_optional_fraction,
    ms_to_fraction,
    require_mappable_transcript,
    require_usable_transcript,
    sample_index_to_fraction,
    snapshot_source_file,
    validate_source_identity_fields,
    verify_source_identity,
    verify_source_snapshot_unchanged,
)
from davinci_ai_cut.video_transcribe.transcribe import (
    transcribe_video,
    write_transcript_output,
)

__all__ = [
    "SCHEMA_VERSION",
    "AudioInfo",
    "ChunkRecord",
    "CoverageInfo",
    "EngineInfo",
    "SourceFileSnapshot",
    "SourceInfo",
    "SpeechRegion",
    "TimeMapping",
    "TokenRecord",
    "TranscribeConfig",
    "TranscriptResult",
    "TranscriptUnusableError",
    "UsabilityInfo",
    "format_optional_fraction",
    "ms_to_fraction",
    "require_mappable_transcript",
    "require_usable_transcript",
    "sample_index_to_fraction",
    "snapshot_source_file",
    "transcribe_video",
    "validate_source_identity_fields",
    "verify_source_identity",
    "verify_source_snapshot_unchanged",
    "write_transcript_output",
]

# endregion
