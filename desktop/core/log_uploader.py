"""
日志上传模块
负责将本地日志上传到服务器进行集中管理
"""

import os
import json
import requests
import uuid
from datetime import datetime
from typing import Optional, Dict, Any
from .config_manager import ConfigManager


class LogUploader:
    """日志上传器"""

    def __init__(self):
        self.config_manager = ConfigManager()
        self.server_url = "http://47.77.214.166:5002/api/logs/upload"
        self._session = requests.Session()
        self._session.timeout = 30

    def get_client_info(self) -> Dict[str, str]:
        """获取客户端信息"""
        config = self.config_manager.load()
        return {
            "client_id": config.client_id,
            "api_key": config.api_key,
            "timestamp": datetime.now().isoformat(),
            "version": self._get_version()
        }

    def _get_version(self) -> str:
        """获取当前版本号"""
        version_file = os.path.join(
            os.path.dirname(__file__), '..', 'version_info.txt'
        )
        if os.path.exists(version_file):
            try:
                with open(version_file, 'r', encoding='utf-8') as f:
                    for line in f:
                        if line.startswith('version='):
                            return line.strip().split('=')[1]
            except Exception:
                pass
        return "1.0.1"

    def upload_log_file(self, log_file_path: str) -> bool:
        """上传单个日志文件"""
        try:
            if not os.path.exists(log_file_path):
                return False

            client_info = self.get_client_info()
            file_name = os.path.basename(log_file_path)
            
            with open(log_file_path, 'rb') as f:
                files = {'log_file': (file_name, f, 'text/plain')}
                data = {
                    'client_info': json.dumps(client_info),
                    'file_name': file_name,
                    'log_id': str(uuid.uuid4())
                }

                response = self._session.post(
                    self.server_url,
                    files=files,
                    data=data
                )

                if response.status_code == 200:
                    return True
                else:
                    return False

        except Exception as e:
            return False

    def upload_log_content(self, content: str, log_type: str = 'application') -> bool:
        """上传日志内容"""
        try:
            client_info = self.get_client_info()
            payload = {
                'client_info': json.dumps(client_info),
                'content': content,
                'log_type': log_type,
                'log_id': str(uuid.uuid4()),
                'timestamp': datetime.now().isoformat()
            }

            response = self._session.post(
                self.server_url.replace('/upload', '/upload_content'),
                json=payload
            )

            return response.status_code == 200

        except Exception as e:
            return False

    def upload_recent_logs(self, max_lines: int = 500) -> bool:
        """上传最近的日志"""
        log_dir = os.path.join(os.path.dirname(__file__), '..', 'logs')
        if not os.path.exists(log_dir):
            return False

        try:
            log_files = sorted(
                [f for f in os.listdir(log_dir) if f.startswith('highlight_') and f.endswith('.log')],
                reverse=True
            )

            for log_file in log_files[:5]:
                file_path = os.path.join(log_dir, log_file)
                if self.upload_log_file(file_path):
                    return True

            return False

        except Exception as e:
            return False

    def get_upload_status(self) -> Dict[str, Any]:
        """获取上传状态"""
        try:
            response = self._session.get(
                self.server_url.replace('/upload', '/status'),
                params={'client_id': self.get_client_info()['client_id']}
            )
            if response.status_code == 200:
                return response.json()
        except Exception:
            pass
        return {"status": "unknown", "last_upload": None, "log_count": 0}
