"""
错误代码定义模块
定义所有错误代码和对应的错误消息
"""

from typing import Dict, Optional

class ErrorCode:
    """错误代码枚举"""
    
    # 通用错误 (1000-1099)
    UNKNOWN_ERROR = 1000
    INVALID_PARAMETER = 1001
    MISSING_REQUIRED = 1002
    FILE_NOT_FOUND = 1003
    PERMISSION_DENIED = 1004
    NETWORK_ERROR = 1005
    TIMEOUT = 1006
    PARSE_ERROR = 1007
    VALIDATION_ERROR = 1008
    RESOURCE_EXHAUSTED = 1009
    
    # 视频处理错误 (2000-2099)
    VIDEO_NOT_FOUND = 2001
    VIDEO_CORRUPTED = 2002
    VIDEO_ENCODE_ERROR = 2003
    VIDEO_DECODE_ERROR = 2004
    VIDEO_FORMAT_NOT_SUPPORTED = 2005
    VIDEO_TRIM_ERROR = 2006
    VIDEO_CONCAT_ERROR = 2007
    VIDEO_WATERMARK_ERROR = 2008
    VIDEO_DURATION_ERROR = 2009
    VIDEO_RESOLUTION_ERROR = 2010
    
    # FFmpeg 错误 (2100-2199)
    FFMPEG_NOT_FOUND = 2101
    FFMPEG_EXEC_ERROR = 2102
    FFMPEG_TIMEOUT = 2103
    FFMPEG_MEMORY_ERROR = 2104
    FFMPEG_CODEC_ERROR = 2105
    FFMPEG_DEVICE_ERROR = 2106
    
    # API 错误 (3000-3099)
    API_AUTH_FAILED = 3001
    API_KEY_INVALID = 3002
    API_RATE_LIMIT = 3003
    API_SERVICE_UNAVAILABLE = 3004
    API_RESPONSE_ERROR = 3005
    API_TIMEOUT = 3006
    API_PARSE_ERROR = 3007
    
    # 配置错误 (4000-4099)
    CONFIG_NOT_FOUND = 4001
    CONFIG_INVALID = 4002
    CONFIG_MISSING_KEY = 4003
    CONFIG_VERSION_MISMATCH = 4004
    
    # 任务处理错误 (5000-5099)
    TASK_NOT_FOUND = 5001
    TASK_ALREADY_RUNNING = 5002
    TASK_CANCELLED = 5003
    TASK_TIMEOUT = 5004
    TASK_FAILED = 5005
    TASK_QUEUE_FULL = 5006
    
    # 目录/文件错误 (6000-6099)
    DIRECTORY_NOT_FOUND = 6001
    DIRECTORY_EMPTY = 6002
    DIRECTORY_PERMISSION = 6003
    FILE_READ_ERROR = 6004
    FILE_WRITE_ERROR = 6005
    FILE_SIZE_EXCEEDED = 6006
    FILE_LOCKED = 6007
    

ERROR_MESSAGES: Dict[int, str] = {
    # 通用错误
    ErrorCode.UNKNOWN_ERROR: "未知错误",
    ErrorCode.INVALID_PARAMETER: "参数无效",
    ErrorCode.MISSING_REQUIRED: "缺少必需参数",
    ErrorCode.FILE_NOT_FOUND: "文件不存在",
    ErrorCode.PERMISSION_DENIED: "权限不足",
    ErrorCode.NETWORK_ERROR: "网络连接错误",
    ErrorCode.TIMEOUT: "操作超时",
    ErrorCode.PARSE_ERROR: "解析错误",
    ErrorCode.VALIDATION_ERROR: "验证失败",
    ErrorCode.RESOURCE_EXHAUSTED: "资源耗尽",
    
    # 视频处理错误
    ErrorCode.VIDEO_NOT_FOUND: "视频文件不存在",
    ErrorCode.VIDEO_CORRUPTED: "视频文件损坏",
    ErrorCode.VIDEO_ENCODE_ERROR: "视频编码错误",
    ErrorCode.VIDEO_DECODE_ERROR: "视频解码错误",
    ErrorCode.VIDEO_FORMAT_NOT_SUPPORTED: "视频格式不支持",
    ErrorCode.VIDEO_TRIM_ERROR: "视频剪切错误",
    ErrorCode.VIDEO_CONCAT_ERROR: "视频拼接错误",
    ErrorCode.VIDEO_WATERMARK_ERROR: "水印添加错误",
    ErrorCode.VIDEO_DURATION_ERROR: "视频时长错误",
    ErrorCode.VIDEO_RESOLUTION_ERROR: "视频分辨率错误",
    
    # FFmpeg 错误
    ErrorCode.FFMPEG_NOT_FOUND: "FFmpeg 未找到",
    ErrorCode.FFMPEG_EXEC_ERROR: "FFmpeg 执行错误",
    ErrorCode.FFMPEG_TIMEOUT: "FFmpeg 超时",
    ErrorCode.FFMPEG_MEMORY_ERROR: "FFmpeg 内存不足",
    ErrorCode.FFMPEG_CODEC_ERROR: "FFmpeg 编码器错误",
    ErrorCode.FFMPEG_DEVICE_ERROR: "FFmpeg 设备错误",
    
    # API 错误
    ErrorCode.API_AUTH_FAILED: "API 认证失败",
    ErrorCode.API_KEY_INVALID: "API Key 无效",
    ErrorCode.API_RATE_LIMIT: "API 请求超限",
    ErrorCode.API_SERVICE_UNAVAILABLE: "API 服务不可用",
    ErrorCode.API_RESPONSE_ERROR: "API 响应错误",
    ErrorCode.API_TIMEOUT: "API 请求超时",
    ErrorCode.API_PARSE_ERROR: "API 响应解析错误",
    
    # 配置错误
    ErrorCode.CONFIG_NOT_FOUND: "配置文件不存在",
    ErrorCode.CONFIG_INVALID: "配置文件无效",
    ErrorCode.CONFIG_MISSING_KEY: "配置缺少必要字段",
    ErrorCode.CONFIG_VERSION_MISMATCH: "配置版本不兼容",
    
    # 任务处理错误
    ErrorCode.TASK_NOT_FOUND: "任务不存在",
    ErrorCode.TASK_ALREADY_RUNNING: "任务已在运行",
    ErrorCode.TASK_CANCELLED: "任务已取消",
    ErrorCode.TASK_TIMEOUT: "任务超时",
    ErrorCode.TASK_FAILED: "任务失败",
    ErrorCode.TASK_QUEUE_FULL: "任务队列已满",
    
    # 目录/文件错误
    ErrorCode.DIRECTORY_NOT_FOUND: "目录不存在",
    ErrorCode.DIRECTORY_EMPTY: "目录为空",
    ErrorCode.DIRECTORY_PERMISSION: "目录权限不足",
    ErrorCode.FILE_READ_ERROR: "文件读取错误",
    ErrorCode.FILE_WRITE_ERROR: "文件写入错误",
    ErrorCode.FILE_SIZE_EXCEEDED: "文件大小超出限制",
    ErrorCode.FILE_LOCKED: "文件被锁定",
    
}


def get_error_message(error_code: int) -> str:
    """获取错误消息"""
    return ERROR_MESSAGES.get(error_code, f"未知错误代码: {error_code}")


def format_error_log(error_code: int, detail: str = "", context: Optional[Dict] = None) -> str:
    """格式化错误日志"""
    message = get_error_message(error_code)
    parts = [f"[ERROR-{error_code}] {message}"]
    
    if detail:
        parts.append(f"详情: {detail}")
    
    if context:
        context_str = ", ".join(f"{k}={v}" for k, v in context.items())
        parts.append(f"上下文: {context_str}")
    
    return " | ".join(parts)
