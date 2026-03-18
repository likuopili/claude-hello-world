import os
import json
import logging
import time
from pathlib import Path
from typing import Optional
from dotenv import load_dotenv
import requests
from bs4 import BeautifulSoup
from mcp.server.fastmcp import FastMCP

# 配置
load_dotenv()
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("urm-mcp-robust")

# 会话缓存文件路径 (保存在当前脚本同目录)
SESSION_CACHE_FILE = Path(__file__).parent / "urm_session_cache.json"

mcp = FastMCP("URM Robust Connector")

class PersistentURMClient:
    def __init__(self):
        self.base_url = os.getenv("URM_BASE_URL", "https://jzinfosys-oauthcenter-stable.djtest.cn/user/login")
        self.session = requests.Session()
        self.is_logged_in = False
        
        # 设置通用 Headers
        self.session.headers.update({
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        })
        
        # 【关键步骤 1】启动时尝试加载已保存的 Session
        self.load_session()

    def load_session(self):
        """从本地文件加载 Cookie，恢复登录状态"""
        if not SESSION_CACHE_FILE.exists():
            logger.info("No cached session found.")
            return

        try:
            with open(SESSION_CACHE_FILE, 'r', encoding='utf-8') as f:
                data = json.load(f)
            
            cookies = data.get('cookies', {})
            login_time = data.get('login_time', 0)
            
            # 简单的过期检查 (例如：超过 24 小时视为过期，具体看 URM 策略)
            if time.time() - login_time > 86400: 
                logger.info("Cached session expired (>24h). Ignoring.")
                os.remove(SESSION_CACHE_FILE)
                return

            # 将 Cookie 注入 Session
            for name, value in cookies.items():
                self.session.cookies.set(name, value, domain=".djtest.cn") # 注意域名范围
            
            self.is_logged_in = True
            logger.info("Session restored from cache successfully.")
            
            # 可选：立即验证一下 Session 是否真的有效 (访问一个受保护页面)
            if not self._verify_session():
                logger.warning("Restored session is invalid (server rejected). Clearing cache.")
                self.logout()
                
        except Exception as e:
            logger.error(f"Failed to load session: {e}")
            if SESSION_CACHE_FILE.exists():
                os.remove(SESSION_CACHE_FILE)

    def save_session(self):
        """将当前 Cookie 保存到本地文件"""
        if not self.is_logged_in:
            return
            
        try:
            # 提取所有 Cookie
            cookies_dict = {c.name: c.value for c in self.session.cookies}
            data = {
                "cookies": cookies_dict,
                "login_time": time.time(),
                "user_agent": self.session.headers.get("User-Agent")
            }
            
            with open(SESSION_CACHE_FILE, 'w', encoding='utf-8') as f:
                json.dump(data, f, indent=2)
            logger.info("Session saved to disk.")
        except Exception as e:
            logger.error(f"Failed to save session: {e}")

    def logout(self):
        """清除本地状态和缓存文件"""
        self.is_logged_in = False
        self.session.cookies.clear()
        if SESSION_CACHE_FILE.exists():
            os.remove(SESSION_CACHE_FILE)
        logger.info("Logged out and cache cleared.")

    def _verify_session(self) -> bool:
        """验证当前 Session 是否有效 (访问一个需要登录的页面)"""
        try:
            # 替换为你系统中确定需要登录才能访问的 URL
            test_url = f"{self.base_url}/a/index" 
            resp = self.session.get(test_url, timeout=5)
            # 如果响应包含“登录”字样或状态码不对，说明失效
            if "login" in resp.url.lower() or "请登录" in resp.text:
                return False
            return True
        except:
            return False

    def login(self, username: str, password: str) -> dict:
        """执行登录并持久化"""
        # 如果已经登录，先退出旧的
        if self.is_logged_in:
            self.logout()

        login_url = f"{self.base_url}" # 需确认实际登录 URL
        
        try:
            # 1. 获取 CSRF (如果需要)
            resp = self.session.get(login_url)
            soup = BeautifulSoup(resp.text, 'html.parser')
            csrf_token = None
            # 根据实际情况调整 selector
            csrf_input = soup.find('input', {'name': 'csrf_token'}) or soup.find('input', {'name': '_token'})
            if csrf_input:
                csrf_token = csrf_input.get('value')

            # 2. 提交登录
            payload = {"username": username, "password": password}
            if csrf_token:
                payload["csrf_token"] = csrf_token
            
            # 注意：这里可能需要根据实际 F12 分析调整 URL 和字段名
            post_resp = self.session.post(login_url, data=payload, allow_redirects=True)
            
            # 3. 验证结果
            # 假设登录成功后 URL 会变化，或者页面包含特定元素
            if "logout" in post_resp.text.lower() or len(self.session.cookies) > 2:
                self.is_logged_in = True
                self.save_session() # 【关键步骤 2】登录成功后立即保存到磁盘
                return {"status": "success", "message": "登录成功，会话已持久化。"}
            else:
                return {"status": "failed", "message": "登录失败，请检查账号密码或验证码。"}
                
        except Exception as e:
            return {"status": "error", "message": str(e)}

    def query_data(self, url_suffix: str) -> dict:
        """通用查询方法"""
        if not self.is_logged_in:
            # 尝试自动恢复（虽然 init 里做了，但以防万一）
            self.load_session()
            if not self.is_logged_in:
                return {"status": "error", "message": "未登录。请先调用 login_to_urm。"}
        
        # 验证会话是否中途失效
        if not self._verify_session():
            self.logout()
            return {"status": "error", "message": "会话已过期，请重新登录。"}

        try:
            full_url = f"{self.base_url}{url_suffix}"
            resp = self.session.get(full_url)
            resp.raise_for_status()
            return {"status": "success", "content": resp.text[:1000]} # 返回前1000字示例
        except Exception as e:
            return {"status": "error", "message": str(e)}

# 全局单例
client = PersistentURMClient()

@mcp.tool()
def login_to_urm(username: str, password: str) -> str:
    """登录 URM 系统。成功后会话将保存，即使重启服务也能自动恢复。"""
    res = client.login(username, password)
    return json.dumps(res, ensure_ascii=False)

@mcp.tool()
def check_status() -> str:
    """检查当前登录状态。"""
    # 强制刷新检查
    if client.is_logged_in and not client._verify_session():
        client.logout()
    
    return json.dumps({"logged_in": client.is_logged_in}, ensure_ascii=False)

@mcp.tool()
def query_customer_list() -> str:
    """查询客户列表 (示例：访问 /a/customer/list)。必须先登录。"""
    # 替换为真实的列表页后缀
    res = client.query_data("/a/customer/list") 
    return json.dumps(res, ensure_ascii=False)

if __name__ == "__main__":
    mcp.run()