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
    SourceInfo,
    SpeechRegion,
    TimeMapping,
    TokenRecord,
    TranscribeConfig,
    TranscriptResult,
    TranscriptUnusableError,
    UsabilityInfo,
    require_mappable_transcript,
    require_usable_transcript,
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
    "SourceInfo",
    "SpeechRegion",
    "TimeMapping",
    "TokenRecord",
    "TranscribeConfig",
    "TranscriptResult",
    "TranscriptUnusableError",
    "UsabilityInfo",
    "require_mappable_transcript",
    "require_usable_transcript",
    "transcribe_video",
    "write_transcript_output",
]

# endregion
