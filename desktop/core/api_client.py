import requests
import json
import uuid
import os
import hashlib
import hmac
from datetime import datetime
from .config_manager import get_runtime_config_path


ROLE_KEY_HASHES = {
    "admin": "149f8812aad526488c131e63380376c58705b49acbdcfabde9b1f8ba98debb69",
    "user": "64dc6200ff41964b4db05f3b7be75ab7690c70b707df7cd45a1e57eac8c79fb5",
    "yiyao_user": "7da361488644f22dcbe6533a40d9ce50d92089e536e80eaaac0b03c61c9494aa",
    "client": "452d3c4dcc7c16c9b556897235a73bcda929923cac0b3ff4d97fced2f0e3243f",
}
ROLE_CLIENT_IDS = {
    "admin": "yy_client_admin",
    "user": "yy_client_user",
    "yiyao_user": "yy_client_yiyao",
    "client": "yy_client_client",
    "dev": "yy_client_dev",
}


def is_api_key_dev_skip_enabled() -> bool:
    value = os.getenv("API_KEY_DEV_SKIP", "").strip().lower()
    return value in {"1", "true", "yes", "on"}


class APIClient:
    _logged_in = False
    _server_available = None
    
    def __init__(self, api_key=None):
        self.base_url = self._get_server_url()
        self.user_type = 'user'
        self.api_key = api_key or self._get_api_key()
        self.session = requests.Session()

        if is_api_key_dev_skip_enabled() and not (self.api_key and self.api_key.strip()):
            self.client_id = ROLE_CLIENT_IDS["dev"]
            self.user_type = 'dev'
            if not APIClient._logged_in:
                print(f"[API] 开发模式免 API Key，client_id: {self.client_id}")
                APIClient._logged_in = True
        else:
            self.client_id = self._get_client_id()
        if self.api_key and self.api_key.strip():
            self._authenticate_by_api_key(self.api_key.strip())
    
    def is_server_reachable(self):
        """检查服务器是否可达（带缓存）"""
        if self._server_available is not None:
            return self._server_available
        
        try:
            response = requests.get(f'{self.base_url}health', timeout=3)
            self._server_available = response.status_code == 200
        except Exception:
            self._server_available = False
        
        return self._server_available
    
    def _get_server_url(self):
        config_path = get_runtime_config_path()
        if os.path.exists(config_path):
            with open(config_path, 'r', encoding='utf-8') as f:
                config = json.load(f)
                return config.get('server_url', 'http://47.77.214.166:5002/api/')
        return 'http://47.77.214.166:5002/api/'
    
    def is_server_available(self, timeout=3):
        """检查服务器是否可用"""
        try:
            response = requests.get(f'{self.base_url}health', timeout=timeout)
            return response.status_code == 200
        except Exception:
            return False
    
    def _get_client_id(self):
        config_path = get_runtime_config_path()
        
        if os.path.exists(config_path):
            with open(config_path, 'r', encoding='utf-8') as f:
                config = json.load(f)
                if 'client_id' in config and config['client_id']:
                    return config['client_id']
        
        new_id = f"client_{uuid.uuid4().hex[:8]}"
        self._save_client_id(new_id)
        return new_id
    
    def _get_api_key(self):
        config_path = get_runtime_config_path()
        if os.path.exists(config_path):
            with open(config_path, 'r', encoding='utf-8') as f:
                config = json.load(f)
                return config.get('api_key', '')
        return ''
    
    def _save_client_id(self, client_id):
        config_path = get_runtime_config_path()
        config = {}
        if os.path.exists(config_path):
            with open(config_path, 'r', encoding='utf-8') as f:
                config = json.load(f)
        config['client_id'] = client_id
        with open(config_path, 'w', encoding='utf-8') as f:
            json.dump(config, f, ensure_ascii=False, indent=2)
    
    def _save_api_key(self, api_key):
        config_path = get_runtime_config_path()
        config = {}
        if os.path.exists(config_path):
            with open(config_path, 'r', encoding='utf-8') as f:
                config = json.load(f)
        config['api_key'] = api_key
        with open(config_path, 'w', encoding='utf-8') as f:
            json.dump(config, f, ensure_ascii=False, indent=2)
    
    def _get_credentials(self):
        return {}
    
    def _authenticate_by_api_key(self, api_key):
        digest = hashlib.sha256(api_key.strip().encode("utf-8")).hexdigest()

        if hmac.compare_digest(digest, ROLE_KEY_HASHES["admin"]):
            self.user_type = 'admin'
            self.client_id = ROLE_CLIENT_IDS["admin"]
            if not APIClient._logged_in:
                print(f"[API] 管理员登录成功，client_id: {self.client_id}")
                APIClient._logged_in = True
        elif hmac.compare_digest(digest, ROLE_KEY_HASHES["user"]):
            self.user_type = 'user'
            self.client_id = ROLE_CLIENT_IDS["user"]
            if not APIClient._logged_in:
                print(f"[API] 用户登录成功，client_id: {self.client_id}")
                APIClient._logged_in = True
        elif hmac.compare_digest(digest, ROLE_KEY_HASHES["yiyao_user"]):
            self.user_type = 'user'
            self.client_id = ROLE_CLIENT_IDS["yiyao_user"]
            if not APIClient._logged_in:
                print(f"[API] 用户登录成功，client_id: {self.client_id}")
                APIClient._logged_in = True
        elif hmac.compare_digest(digest, ROLE_KEY_HASHES["client"]):
            self.user_type = 'client'
            self.client_id = ROLE_CLIENT_IDS["client"]
            if not APIClient._logged_in:
                print(f"[API] 客户端登录成功，client_id: {self.client_id}")
                APIClient._logged_in = True
        else:
            self.user_type = 'unknown'
            print(f"[API] 无法识别的API密钥")
    
    def set_api_key(self, api_key):
        """设置API密钥并进行认证"""
        self.api_key = api_key
        self._save_api_key(api_key)
        self._authenticate_by_api_key(api_key)
    
    def get_user_type(self):
        """获取当前用户类型"""
        return self.user_type
    
    def is_admin(self):
        """判断是否为管理员"""
        return self.user_type == 'admin'
    
    def _get_headers(self):
        headers = {
            'Content-Type': 'application/json',
            'X-Client-ID': self.client_id
        }
        if self.api_key:
            headers['Authorization'] = f'Bearer {self.api_key}'
        return headers
    
    def create_task(self, drama_name, max_clips=0, input_dir=None, output_dir=None):
        task_id = f"task_{uuid.uuid4().hex[:12]}"
        data = {
            'task_id': task_id,
            'client_id': self.client_id,
            'drama_name': drama_name,
            'max_clips': max_clips,
            'input_dir': input_dir,
            'output_dir': output_dir
        }
        
        try:
            response = requests.post(
                f'{self.base_url}task/create',
                json=data,
                headers=self._get_headers(),
                timeout=10
            )
            if response.status_code == 201:
                return response.json().get('task', {'task_id': task_id})
            else:
                print(f"[API] 创建任务失败，状态码: {response.status_code}")
        except requests.exceptions.ConnectionError:
            print(f"[API] 无法连接到服务器: {self.base_url}")
        except requests.exceptions.Timeout:
            print(f"[API] 连接超时")
        except Exception as e:
            print(f"[API] 创建任务失败: {e}")
        
        return {'task_id': task_id}
    
    def update_task_status(
        self,
        task_id,
        status,
        actual_clips=None,
        error_step=None,
        error_detail=None,
        in_time=None,
        out_time=None,
        video_time_change=None,
        weight=None,
        final_start_time=None,
        final_end_time=None,
        preprocess_start_time=None,
        preprocess_end_time=None,
        start_Time=None,
        end_Time=None,
        result_manifest=None,
        expected_clips=None,
        warnings=None,
        stop_reason=None,
    ):
        # 优雅降级：如果服务器不可达，跳过更新
        if not self.is_server_reachable():
            print(f"[API] 服务器不可达，跳过任务状态更新: {task_id}")
            return True

        data = {
            'task_id': task_id,
            'status': status
        }

        if status in ('success', 'partial'):
            data['actual_clips'] = actual_clips
            data['error_step'] = error_step or ''
            data['error_detail'] = error_detail or ''
            if expected_clips is not None:
                data['expected_clips'] = expected_clips
            if result_manifest is not None:
                data['result_manifest'] = result_manifest
            if warnings is not None:
                data['warnings'] = warnings
            # 添加所有时间轴相关字段，即使是空列表也要添加
            if final_start_time is not None:
                data['final_start_time'] = final_start_time
            if final_end_time is not None:
                data['final_end_time'] = final_end_time
            # 预处理时间轴 - 优先使用 start_Time/end_Time，其次是 preprocess_start_time/preprocess_end_time，最后是 in_time/out_time
            if start_Time is not None:
                data['start_Time'] = start_Time
            elif preprocess_start_time is not None:
                data['start_Time'] = preprocess_start_time
            elif in_time is not None:
                data['start_Time'] = in_time
            if end_Time is not None:
                data['end_Time'] = end_Time
            elif preprocess_end_time is not None:
                data['end_Time'] = preprocess_end_time
            elif out_time is not None:
                data['end_Time'] = out_time
            if video_time_change is not None:
                data['video_time_change'] = video_time_change
            if weight is not None:
                data['weight'] = weight
            # 同时也添加旧字段，确保兼容性
            if in_time is not None:
                data['in_time'] = in_time
            if out_time is not None:
                data['out_time'] = out_time
        elif status == 'failed':
            data['error_step'] = error_step
            data['error_detail'] = error_detail
            if actual_clips is not None:
                data['actual_clips'] = actual_clips
        elif status in ('paused', 'cancelled'):
            data['stop_reason'] = stop_reason or error_detail or ''

        # 详细打印发送的数据，方便调试
        print(f"[API] 更新任务请求: task_id={task_id}, status={status}, actual_clips={actual_clips}")
        print(f"[API] 发送数据包含字段: {list(data.keys())}")
        if 'final_start_time' in data:
            print(f"[API] final_start_time 长度: {len(data['final_start_time']) if data['final_start_time'] else 0}")
        if 'final_end_time' in data:
            print(f"[API] final_end_time 长度: {len(data['final_end_time']) if data['final_end_time'] else 0}")
        if 'start_Time' in data:
            print(f"[API] start_Time 长度: {len(data['start_Time']) if data['start_Time'] else 0}")
        if 'end_Time' in data:
            print(f"[API] end_Time 长度: {len(data['end_Time']) if data['end_Time'] else 0}")
        if 'video_time_change' in data:
            print(f"[API] video_time_change 长度: {len(data['video_time_change']) if data['video_time_change'] else 0}")
        if 'weight' in data:
            print(f"[API] weight 长度: {len(data['weight']) if data['weight'] else 0}")
        try:
            response = requests.post(
                f'{self.base_url}task/update',
                json=data,
                headers=self._get_headers(),
                timeout=10
            )
            print(f"[API] 更新任务响应: status_code={response.status_code}")
            return response.status_code == 200
        except requests.exceptions.ConnectionError:
            print(f"[API] 无法连接到服务器: {self.base_url}")
        except requests.exceptions.Timeout:
            print(f"[API] 连接超时")
        except Exception as e:
            print(f"[API] 更新任务状态失败: {e}")
        
        return False
    
    def get_task_list(self, page=1, limit=20):
        try:
            response = self.session.get(
                f'{self.base_url}task/list',
                params={
                    'client_id': self.client_id,
                    'page': page,
                    'limit': limit,
                    'fields': 'list'
                },
                headers=self._get_headers(),
                timeout=(3, 8)
            )
            if response.status_code == 200:
                return response.json()
            else:
                print(f"[API] 获取任务列表失败，状态码: {response.status_code}")
        except requests.exceptions.ConnectionError:
            print(f"[API] 无法连接到服务器: {self.base_url}")
        except requests.exceptions.Timeout:
            print(f"[API] 连接超时")
        except Exception as e:
            print(f"[API] 获取任务列表失败: {e}")
        
        return {'success': True, 'tasks': [], 'total': 0}
    
    def get_monthly_stats(self):
        try:
            response = requests.get(
                f'{self.base_url}stats/monthly',
                params={'client_id': self.client_id},
                headers=self._get_headers(),
                timeout=10
            )
            if response.status_code == 200:
                return response.json()
        except Exception as e:
            print(f"[API] 获取统计失败: {e}")
        
        return None
    
    def get_total_stats(self):
        try:
            response = requests.get(
                f'{self.base_url}stats/total',
                params={'client_id': self.client_id},
                headers=self._get_headers(),
                timeout=10
            )
            if response.status_code == 200:
                return response.json()
        except Exception as e:
            print(f"[API] 获取统计失败: {e}")
        
        return None
    
    def get_task_detail(self, task_id):
        """获取任务详情（包含时间轴数据）"""
        try:
            print(f"[API] 正在获取任务详情: task_id={task_id}")
            response = requests.get(
                f'{self.base_url}task/detail',
                params={'task_id': task_id, 'client_id': self.client_id},
                headers=self._get_headers(),
                timeout=10
            )
            print(f"[API] 任务详情响应状态码: {response.status_code}")
            if response.status_code == 200:
                result = response.json()
                print(f"[API] 任务详情响应: {json.dumps(result, ensure_ascii=False)[:500]}...")
                if result and result.get('success') and result.get('task'):
                    task = result.get('task', {})
                    print(f"[API] 任务包含字段: {list(task.keys())}")
                    # 打印时间轴相关字段
                    for field in ['final_start_time', 'final_end_time', 'start_Time', 'end_Time', 'video_time_change', 'weight', 'in_time', 'out_time']:
                        if field in task:
                            val = task[field]
                            print(f"[API] {field}: 类型={type(val)}, 长度={len(val) if isinstance(val, (list, str)) else 'N/A'}")
                return result
            if response.status_code == 404:
                print(f"[API] 任务不存在: {task_id}")
                return None
            print(f"[API] 获取任务详情失败，状态码: {response.status_code}")
            print(f"[API] 响应内容: {response.text[:500]}")
        except requests.exceptions.ConnectionError:
            print(f"[API] 无法连接到服务器: {self.base_url}")
        except requests.exceptions.Timeout:
            print(f"[API] 连接超时")
        except Exception as e:
            print(f"[API] 获取任务详情失败: {e}")
            import traceback
            traceback.print_exc()
        
        return None
