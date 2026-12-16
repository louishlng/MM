"""Small local access-control primitives. No external identity provider."""
import hashlib,hmac,secrets
ROLES=("admin","risk","trader","viewer")
def hash_password(password,salt=None):
    if not isinstance(password,str) or len(password)<12 or len(password)>256:raise ValueError("Password must be 12–256 characters.")
    salt=salt or secrets.token_hex(16)
    return salt+":"+hashlib.pbkdf2_hmac("sha256",password.encode(),bytes.fromhex(salt),600000).hex()
def verify_password(password,encoded):
    try:return hmac.compare_digest(hash_password(password,encoded.split(":")[0]),encoded)
    except (ValueError,TypeError):return False
def allowed(role,method,path):
    if role not in ROLES:return False
    if path.startswith("/api/institution/users"):return role=="admin"
    if method in ("GET","HEAD","OPTIONS"):return True
    if method=="POST" and path in ("/api/institution/assistant","/api/governance/market-compare"):return True
    if role=="admin":return True
    if role=="viewer":return False
    trade_ops=path in ("/api/price","/api/price-product","/api/control/preview","/api/blotter/trades","/api/blotter/assignment","/api/blotter/demo")
    if role=="trader":return trade_ops
    if role=="risk":return path not in ("/api/blotter/trades","/api/blotter/assignment","/api/blotter/demo")
    return False
