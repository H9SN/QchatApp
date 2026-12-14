#!/usr/bin/env python3
# Qchat Network v4 - reply, forward, full profile, banner, all image formats
import os,json,time,hmac,hashlib,base64,struct,secrets,sqlite3,ssl,queue,threading,subprocess,re,mimetypes,socket
from http.server import ThreadingHTTPServer,BaseHTTPRequestHandler
from urllib.parse import urlparse,parse_qs,quote,unquote
BASE=os.path.dirname(os.path.abspath(__file__));DB=os.path.join(BASE,'qchat.db');UP=os.path.join(BASE,'uploads')
CRT=os.path.join(BASE,'qchat.crt');KEY=os.path.join(BASE,'qchat.key')
PORT=int(os.environ.get('PORT',5001));MAXF=4<<30;TLS=False;os.makedirs(UP,exist_ok=True)

def q(sql,a=(),one=False):
    c=sqlite3.connect(DB,timeout=30);c.row_factory=sqlite3.Row
    try:
        cur=c.execute(sql,a);c.commit()
        if sql[:6].lower()=='insert':return cur.lastrowid
        return cur.fetchone() if one else cur.fetchall()
    finally:c.close()

def add_col(t,c,typ):
    try:q(f'alter table {t} add column {c} {typ}')
    except:pass

def init():
    q('create table if not exists users(id integer primary key,email text unique collate nocase,username text unique collate nocase,salt text,pw text,totp text,totp_on integer default 0,ts real)')
    q('create table if not exists sessions(th text primary key,uid integer,exp real)')
    q('create table if not exists messages(id integer primary key,s integer,r integer,gid integer,body text,fid text,fname text,mime text,size integer,ts real)')
    q('create table if not exists settings(uid integer primary key,data text)')
    q('create table if not exists stickers(id integer primary key,uid integer,fid text,src_fid text,ts real)')
    q('create table if not exists profiles(uid integer primary key,display_name text,bio text,avatar_fid text,banner_fid text)')
    q('create table if not exists groups(id integer primary key,name text,owner integer,avatar_fid text,ts real)')
    q('create table if not exists group_members(gid integer,uid integer,ts real,primary key(gid,uid))')
    q('create table if not exists conv_walls(a integer,b integer,wall text,custom_fid text,primary key(a,b))')
    q('create table if not exists posts(id integer primary key,uid integer,body text,fid text,fname text,mime text,size integer,ts real)')
    q('create table if not exists post_likes(pid integer,uid integer,primary key(pid,uid))')
    q('create table if not exists friends(a integer,b integer,ts real,primary key(a,b))')
    q('create table if not exists blocks(blocker integer,blocked integer,ts real,primary key(blocker,blocked))')
    q('create table if not exists msg_hidden(mid integer,uid integer,primary key(mid,uid))')
    q('create table if not exists chat_clears(a integer,b integer,ts real,primary key(a,b))')
    q('create table if not exists group_clears(gid integer,uid integer,ts real,primary key(gid,uid))')
    add_col('messages','gid','integer')
    add_col('messages','deleted','integer default 0')
    add_col('messages','reply_to','integer')
    add_col('stickers','src_fid','text')
    q('create index if not exists mi on messages(s,r)')
    q('create index if not exists mi2 on messages(gid)')

th=lambda t:hashlib.sha256(t.encode()).hexdigest()
def hp(pw,salt):return hashlib.scrypt(pw.encode(),salt=bytes.fromhex(salt),n=2**14,r=8,p=1,dklen=32).hex()
def totp(sec,t):
    h=hmac.new(base64.b32decode(sec),struct.pack('>Q',int(t//30)),'sha1').digest();o=h[-1]&15
    return '%06d'%((struct.unpack('>I',h[o:o+4])[0]&0x7fffffff)%10**6)
def tv(sec,code):return any(hmac.compare_digest(totp(sec,time.time()+d*30),str(code).strip()) for d in(-1,0,1))
SUB={};LK=threading.Lock();TICK={};FAIL={}
def push(uid,d):
    for qu in list(SUB.get(uid,[])):qu.put(d)
def presence():
    for uid in list(SUB):push(uid,{'type':'presence'})
def limited(k):
    n,t=FAIL.get(k,(0,0));return n>=6 and time.time()-t<300
def fail(k):n,t=FAIL.get(k,(0,0));FAIL[k]=(n+1,time.time())

def wkey(a,b):return (a,b) if a<b else (b,a)
def is_friend(a,b):
    x,y=wkey(a,b)
    return bool(q('select 1 from friends where a=? and b=?',(x,y),one=True))
def is_blocked(a,b):
    return bool(q('select 1 from blocks where (blocker=? and blocked=?) or (blocker=? and blocked=?)',(a,b,b,a),one=True))
def blocked_by(blocker,blocked):
    return bool(q('select 1 from blocks where blocker=? and blocked=?',(blocker,blocked),one=True))

def reply_info(rep):
    txt=(rep['body'] or '')[:80]
    if rep['fname']=='sticker.png':txt='ملصق'
    elif rep['fid'] and not txt:txt='📎 ملف'
    elif rep['fid']:txt='📎 '+txt
    return {'id':rep['id'],'s':rep['s'],'text':txt or '📎'}

def mj(r,replies=None):
    rep=None
    if replies is not None and r['reply_to']:
        rep=replies.get(r['reply_to'])
    return {'id':r['id'],'s':r['s'],'r':r['r'],'gid':r['gid'],'text':r['body'],'ts':r['ts'],
            'reply_to':rep,
            'f':({'id':r['fid'],'name':r['fname'],'mime':r['mime'],'size':r['size']} if r['fid'] else None)}

def attach_replies(rows):
    rows=list(rows)
    ids=[r['reply_to'] for r in rows if r['reply_to']]
    if not ids:return rows,{}
    ph=','.join('?'*len(ids))
    reps={}
    for rep in q(f'select id,s,body,fid,fname from messages where id in ({ph})',ids):
        reps[rep['id']]=reply_info(rep)
    return rows,reps

def clean(b):
    o={}
    if b.get('theme') in('dark','light'):o['theme']=b['theme']
    if b.get('font') in('s','m','l'):o['font']=b['font']
    if re.fullmatch(r'#[0-9a-fA-F]{6}',str(b.get('accent',''))):o['accent']=b['accent']
    if re.fullmatch(r'w\d|custom',str(b.get('wall',''))):o['wall']=b['wall']
    for k in('anim','enter','sound'):
        if isinstance(b.get(k),bool):o[k]=b[k]
    return o

def file_ok(fid):
    return bool(re.fullmatch(r'[0-9a-f]{32}',str(fid or ''))) and os.path.exists(os.path.join(UP,fid))

class H(BaseHTTPRequestHandler):
    protocol_version='HTTP/1.1'
    def log_message(self,*a):pass
    def handle(self):
        try:super().handle()
        except(OSError,ssl.SSLError):pass
    def send(self,code,body,ct='text/html; charset=utf-8',hd=None):
        self.send_response(code);self.send_header('Content-Type',ct);self.send_header('Content-Length',str(len(body)));self.send_header('X-Content-Type-Options','nosniff')
        for k,v in(hd or{}).items():self.send_header(k,v)
        self.end_headers();self.wfile.write(body)
    def js(self,o,code=200,hd=None):
        if code>=400:self.close_connection=True
        self.send(code,json.dumps(o).encode(),'application/json',hd)
    def static(self,n,ct,cc):
        try:d=open(os.path.join(BASE,n),'rb').read()
        except OSError:return self.js({'error':'missing '+n},404)
        self.send(200,d,ct,{'Cache-Control':cc})
    def user(self):
        m=re.search(r'sid=([\w-]+)',self.headers.get('Cookie',''))
        if not m:return None
        return q('select u.id,u.email,u.username,u.totp_on,u.totp from sessions s join users u on u.id=s.uid where s.th=? and s.exp>?',(th(m[1]),time.time()),one=True)
    def sess(self,uid):
        t=secrets.token_urlsafe(32);q('insert into sessions values(?,?,?)',(th(t),uid,time.time()+7*86400))
        return {'Set-Cookie':f'sid={t}; HttpOnly; SameSite=Strict; Path=/; Max-Age=604800'+('; Secure' if TLS else '')}
    def me(self,u):
        p=q('select * from profiles where uid=?',(u['id'],),one=True)
        return {'id':u['id'],'email':u['email'],'username':u['username'],'totp':bool(u['totp_on']),
                'display_name':(p['display_name'] if p and p['display_name'] else u['username']),
                'avatar_fid':(p['avatar_fid'] if p else None)}

    def do_GET(self):
        p=urlparse(self.path);qs=parse_qs(p.query)
        if p.path=='/':return self.static('index.html','text/html; charset=utf-8','no-store')
        if p.path=='/logo.svg':return self.static('logo.svg','image/svg+xml','max-age=3600')
        if p.path=='/favicon.ico':return self.send(204,b'')
        if p.path=='/api/ping':return self.js({'ok':1,'ts':time.time()})
        u=self.user()
        if not u:return self.js({'error':'غير مسجل الدخول'},401)
        if p.path=='/api/me':return self.js(self.me(u))
        if p.path=='/api/users':
            q0=qs.get('q',[''])[0].strip()
            if not q0:return self.js([])
            s='%'+q0.replace('%','')+'%'
            rows=q('''select u.id,u.username,p.display_name,p.avatar_fid,
                        exists(select 1 from blocks where blocker=? and blocked=u.id) as blocked_by_me,
                        exists(select 1 from blocks where blocker=u.id and blocked=?) as blocked_me
                     from users u left join profiles p on p.uid=u.id
                     where u.id!=? and u.username like ?
                     order by case when u.username=? then 0 when u.username like ? then 1 else 2 end, u.username
                     limit 50''',(u['id'],u['id'],u['id'],s,q0,q0+'%'))
            return self.js([{'id':r['id'],'username':r['username'],
                             'display_name':r['display_name'] or r['username'],
                             'avatar_fid':r['avatar_fid'],
                             'online':bool(SUB.get(r['id'])),
                             'is_friend':is_friend(u['id'],r['id']),
                             'blocked_by_me':bool(r['blocked_by_me']),
                             'blocked_me':bool(r['blocked_me'])} for r in rows])
        if p.path=='/api/friends':
            rows=q('''select u.id,u.username,p.display_name,p.avatar_fid
                     from friends f
                     join users u on u.id=case when f.a=? then f.b else f.a end
                     left join profiles p on p.uid=u.id
                     where (f.a=? or f.b=?) and not exists(select 1 from blocks where blocker=? and blocked=u.id)
                     order by u.username''',(u['id'],u['id'],u['id'],u['id']))
            return self.js([{'id':r['id'],'username':r['username'],
                             'display_name':r['display_name'] or r['username'],
                             'avatar_fid':r['avatar_fid'],
                             'online':bool(SUB.get(r['id'])),
                             'is_friend':True,'blocked_by_me':False,'blocked_me':False} for r in rows])
        if p.path=='/api/messages':
            if 'gid' in qs:
                gid=int(qs['gid'][0])
                if not q('select 1 from group_members where gid=? and uid=?',(gid,u['id']),one=True):
                    return self.js({'error':'ليس عضواً'},403)
                gc=q('select ts from group_clears where gid=? and uid=?',(gid,u['id']),one=True)
                clear_ts=gc['ts'] if gc else 0
                rows=q('''select * from (select * from messages where gid=? and deleted=0 and ts>?
                          and id not in(select mid from msg_hidden where uid=?)
                          order by id desc limit 300) order by id''',(gid,clear_ts,u['id']))
            else:
                o=int(qs.get('with',['0'])[0]);a,b=wkey(u['id'],o)
                cr=q('select ts from chat_clears where a=? and b=?',(a,b),one=True)
                clear_ts=cr['ts'] if cr else 0
                rows=q('''select * from (select * from messages 
                          where ((s=? and r=?) or (s=? and r=?)) and deleted=0 and ts>?
                          and id not in(select mid from msg_hidden where uid=?)
                          order by id desc limit 300) order by id''',(u['id'],o,o,u['id'],clear_ts,u['id']))
            rows,reps=attach_replies(rows)
            return self.js([mj(r,reps) for r in rows])
        if p.path=='/api/settings':
            r=q('select data from settings where uid=?',(u['id'],),one=True);return self.js(json.loads(r['data']) if r else {})
        if p.path=='/api/stickers':
            return self.js([{'id':r['id'],'fid':r['fid'],'src_fid':r['src_fid']} for r in q('select id,fid,src_fid from stickers where uid=? order by id desc',(u['id'],))])
        if p.path=='/api/groups':
            rows=q('''select g.id,g.name,g.avatar_fid,(select count(*) from group_members where gid=g.id) as n
                     from groups g join group_members m on m.gid=g.id where m.uid=? order by g.id desc''',(u['id'],))
            return self.js([{'id':r['id'],'name':r['name'],'avatar_fid':r['avatar_fid'],'members':r['n']} for r in rows])
        if p.path=='/api/groups/info':
            gid=int(qs.get('gid',['0'])[0])
            g=q('select * from groups where id=?',(gid,),one=True)
            if not g:return self.js({'error':'404'},404)
            if not q('select 1 from group_members where gid=? and uid=?',(gid,u['id']),one=True):
                return self.js({'error':'ليس عضواً'},403)
            mems=q('''select u.id,u.username,p.display_name,p.avatar_fid from group_members m
                      join users u on u.id=m.uid left join profiles p on p.uid=u.id where m.gid=?''',(gid,))
            return self.js({'id':g['id'],'name':g['name'],'owner':g['owner'],'avatar_fid':g['avatar_fid'],
                            'members':[{'id':m['id'],'username':m['username'],
                                       'display_name':m['display_name'] or m['username'],
                                       'avatar_fid':m['avatar_fid']} for m in mems]})
        if p.path=='/api/profile':
            uid=int(qs.get('uid',['0'])[0]) or u['id']
            pu=q('select * from users where id=?',(uid,),one=True)
            if not pu:return self.js({'error':'404'},404)
            pf=q('select * from profiles where uid=?',(uid,),one=True)
            postn=q('select count(*) c from posts where uid=?',(uid,),one=True)['c']
            return self.js({'id':pu['id'],'username':pu['username'],
                            'display_name':(pf['display_name'] if pf and pf['display_name'] else pu['username']),
                            'bio':(pf['bio'] if pf else ''),
                            'avatar_fid':(pf['avatar_fid'] if pf else None),
                            'banner_fid':(pf['banner_fid'] if pf else None),
                            'posts':postn,
                            'is_friend':is_friend(u['id'],uid) if uid!=u['id'] else False,
                            'blocked_by_me':blocked_by(u['id'],uid),
                            'has_blocked_me':blocked_by(uid,u['id'])})
        if p.path=='/api/blocked':
            rows=q('''select u.id,u.username,p.display_name,p.avatar_fid
                     from blocks b join users u on u.id=b.blocked
                     left join profiles p on p.uid=u.id
                     where b.blocker=? order by u.username''',(u['id'],))
            return self.js([{'id':r['id'],'username':r['username'],
                             'display_name':r['display_name'] or r['username'],
                             'avatar_fid':r['avatar_fid']} for r in rows])
        if p.path=='/api/posts':
            uid_f=int(qs.get('uid',['0'])[0]) or None
            before=float(qs.get('before',['0'])[0] or 0) or time.time()+1
            if uid_f:
                rows=q('''select p.*,u.username,pr.display_name,pr.avatar_fid,
                            (select count(*) from post_likes where pid=p.id) as likes,
                            exists(select 1 from post_likes where pid=p.id and uid=?) as liked
                         from posts p join users u on u.id=p.uid left join profiles pr on pr.uid=p.uid
                         where p.ts<? and p.uid=? order by p.ts desc limit 30''',(u['id'],before,uid_f))
            else:
                rows=q('''select p.*,u.username,pr.display_name,pr.avatar_fid,
                            (select count(*) from post_likes where pid=p.id) as likes,
                            exists(select 1 from post_likes where pid=p.id and uid=?) as liked
                         from posts p join users u on u.id=p.uid left join profiles pr on pr.uid=p.uid
                         where p.ts<? order by p.ts desc limit 30''',(u['id'],before))
            return self.js([{'id':r['id'],'uid':r['uid'],'username':r['username'],
                             'display_name':r['display_name'] or r['username'],'avatar_fid':r['avatar_fid'],
                             'body':r['body'],'ts':r['ts'],'likes':r['likes'],'liked':bool(r['liked']),
                             'f':({'id':r['fid'],'name':r['fname'],'mime':r['mime'],'size':r['size']} if r['fid'] else None)} for r in rows])
        if p.path=='/api/wall':
            o=int(qs.get('with',['0'])[0]);a,b=wkey(u['id'],o)
            r=q('select * from conv_walls where a=? and b=?',(a,b),one=True)
            if not r:return self.js({'wall':'w1'})
            return self.js({'wall':r['wall'] or 'w1','custom':bool(r['custom_fid'])})
        if p.path=='/api/events':return self.events(u)
        if p.path.startswith('/wall/'):
            try:a,b=[int(x) for x in p.path[6:].split('-')]
            except:return self.js({'error':'404'},404)
            if u['id'] not in (a,b):return self.js({'error':'403'},403)
            r=q('select custom_fid from conv_walls where a=? and b=?',(a,b),one=True)
            if not r or not r['custom_fid']:return self.js({'error':'404'},404)
            return self.raw_file(r['custom_fid'],'wall.jpg','image/jpeg',False)
        if p.path.startswith('/av/'):
            fid=p.path[4:]
            if not file_ok(fid):return self.js({'error':'404'},404)
            if not q('select 1 from profiles where avatar_fid=? or banner_fid=?',(fid,fid),one=True):
                return self.js({'error':'404'},404)
            return self.raw_file(fid,'img','image/jpeg',False)
        if p.path.startswith('/f/'):return self.file(u,p.path[3:],qs)
        self.js({'error':'404'},404)

    def raw_file(self,fid,name,mime,dl):
        path=os.path.join(UP,fid)
        if not os.path.exists(path):return self.js({'error':'404'},404)
        size=os.path.getsize(path)
        self.send_response(200);self.send_header('Content-Type',mime);self.send_header('Content-Length',str(size))
        self.send_header('Cache-Control','private, max-age=86400');self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Content-Disposition',('attachment' if dl else 'inline')+"; filename*=UTF-8''"+quote(name))
        self.end_headers()
        with open(path,'rb') as f:
            while True:
                d=f.read(65536)
                if not d:break
                self.wfile.write(d)

    def events(self,u):
        self.send_response(200);self.send_header('Content-Type','text/event-stream');self.send_header('Cache-Control','no-cache');self.send_header('Connection','close');self.end_headers()
        qu=queue.Queue();first=False
        with LK:
            first=not SUB.get(u['id']);SUB.setdefault(u['id'],[]).append(qu)
        if first:presence()
        try:
            self.wfile.write(b': ok\n\n');self.wfile.flush()
            while True:
                try:self.wfile.write(b'data: '+json.dumps(qu.get(timeout=15)).encode()+b'\n\n')
                except queue.Empty:self.wfile.write(b': k\n\n')
                self.wfile.flush()
        except OSError:pass
        finally:
            with LK:
                SUB[u['id']].remove(qu);last=not SUB[u['id']]
                if last:del SUB[u['id']]
            if last:presence()
            self.close_connection=True

    def file(self,u,fid,qs):
        ok=re.fullmatch(r'[0-9a-f]{32}',fid)
        r=q('select * from messages where fid=? and (s=? or r=? or gid in (select gid from group_members where uid=?))',(fid,u['id'],u['id'],u['id']),one=True) if ok else None
        if not r and ok:
            pr=q('select fname,mime,size from posts where fid=?',(fid,),one=True)
            if pr:r=pr
        if not r and ok and q('select 1 from stickers where fid=? and uid=?',(fid,u['id']),one=True):r={'fname':'sticker.png','mime':'image/png','size':0}
        if not r:return self.js({'error':'404'},404)
        is_voice=r['fname'] and r['fname'].startswith('voice-')
        if is_voice and 'dl' in qs:return self.js({'error':'التنزيل غير مسموح للبصمات الصوتية'},403)
        path=os.path.join(UP,fid);size=os.path.getsize(path);mime=r['mime'] or 'application/octet-stream'
        if not re.match(r'(image/(png|jpe?g|gif|webp|avif|bmp|svg)|video/|audio/|application/pdf)',mime):
            mime='text/plain; charset=utf-8' if mime.startswith('text/') or re.search('json|xml|javascript|svg',mime) else 'application/octet-stream'
        a,b,code=0,size-1,200;m=re.match(r'bytes=(\d*)-(\d*)',self.headers.get('Range',''))
        if m and(m[1] or m[2]):
            if m[1]:a=int(m[1]);b=min(int(m[2]),size-1) if m[2] else b
            else:a=max(0,size-int(m[2]))
            if a>b:return self.send(416,b'',hd={'Content-Range':f'bytes */{size}'})
            code=206
        self.send_response(code);self.send_header('Content-Type',mime);self.send_header('Accept-Ranges','bytes');self.send_header('Cache-Control','private, max-age=86400');self.send_header('Content-Length',str(b-a+1));self.send_header('X-Content-Type-Options','nosniff')
        if code==206:self.send_header('Content-Range',f'bytes {a}-{b}/{size}')
        self.send_header('Content-Disposition',('attachment' if ('dl' in qs and not is_voice) else 'inline')+"; filename*=UTF-8''"+quote(r['fname']));self.end_headers()
        with open(path,'rb') as f:
            f.seek(a);n=b-a+1
            while n>0:
                d=f.read(min(65536,n))
                if not d:break
                self.wfile.write(d);n-=len(d)

    def add(self,u,to,text,f=None,gid=None,reply_to=None):
        f=f or(None,None,None,None)
        i=q('insert into messages(s,r,gid,body,fid,fname,mime,size,ts,reply_to) values(?,?,?,?,?,?,?,?,?,?)',
            (u['id'],to if not gid else None,gid,text,*f,time.time(),reply_to))
        row=q('select * from messages where id=?',(i,),one=True)
        m=mj(row)
        if reply_to:
            rep=q('select id,s,body,fid,fname from messages where id=?',(reply_to,),one=True)
            if rep:m['reply_to']=reply_info(rep)
        if gid:
            for mb in q('select uid from group_members where gid=?',(gid,)):
                push(mb['uid'],{'type':'msg','m':m})
        else:
            push(to,{'type':'msg','m':m});push(u['id'],{'type':'msg','m':m})

    def do_POST(self):
        p=urlparse(self.path);qs=parse_qs(p.query);u=self.user();ip=self.client_address[0]
        try:
            if p.path=='/api/upload':
                if not u:return self.js({'error':'غير مسجل الدخول'},401)
                return self.upload(u,qs)
            n=int(self.headers.get('Content-Length',0));b=json.loads(self.rfile.read(n)) if 0<n<8<<20 else {}
            g=lambda k:str(b.get(k,'')).strip()
            if p.path=='/api/register':
                e,un,pw=g('email').lower(),g('username'),str(b.get('password',''))
                if not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+',e) or not re.fullmatch(r'\w{3,20}',un,re.A) or len(pw)<8:
                    return self.js({'error':'تحقق من البريد/اسم المستخدم(3-20)/كلمة المرور(8+)'},400)
                if q('select 1 from users where email=? or username=?',(e,un),one=True):return self.js({'error':'مستخدم'},409)
                s=secrets.token_hex(16);uid=q('insert into users(email,username,salt,pw,ts) values(?,?,?,?,?)',(e,un,s,hp(pw,s),time.time()))
                return self.js({'ok':1},200,self.sess(uid))
            if p.path=='/api/login':
                e=g('email').lower();k=ip+e
                if limited(k):return self.js({'error':'محاولات كثيرة'},429)
                r=q('select * from users where email=?',(e,),one=True)
                if not r or not hmac.compare_digest(hp(str(b.get('password','')),r['salt']),r['pw']):fail(k);return self.js({'error':'بيانات خاطئة'},401)
                if r['totp_on']:t=secrets.token_urlsafe(16);TICK[t]=[r['id'],time.time()+300,0];return self.js({'ticket':t})
                return self.js({'ok':1},200,self.sess(r['id']))
            if p.path=='/api/login2fa':
                t=TICK.get(g('ticket'))
                if not t or t[1]<time.time() or t[2]>=5:return self.js({'error':'انتهت'},401)
                r=q('select totp from users where id=?',(t[0],),one=True)
                if not tv(r['totp'],g('code')):t[2]+=1;return self.js({'error':'رمز خاطئ'},401)
                del TICK[g('ticket')];return self.js({'ok':1},200,self.sess(t[0]))
            if not u:return self.js({'error':'غير مسجل الدخول'},401)
            if p.path=='/api/logout':
                m=re.search(r'sid=([\w-]+)',self.headers.get('Cookie',''));q('delete from sessions where th=?',(th(m[1]),))
                return self.js({'ok':1},200,{'Set-Cookie':'sid=; Max-Age=0; Path=/'})
            if p.path=='/api/friend/add':
                uid=int(b.get('uid',0))
                if uid==u['id'] or not q('select 1 from users where id=?',(uid,),one=True):return self.js({'error':'bad'},400)
                a,bb=wkey(u['id'],uid)
                q('insert or ignore into friends(a,b,ts) values(?,?,?)',(a,bb,time.time()))
                return self.js({'ok':1})
            if p.path=='/api/friend/remove':
                uid=int(b.get('uid',0));a,bb=wkey(u['id'],uid)
                q('delete from friends where a=? and b=?',(a,bb));return self.js({'ok':1})
            if p.path=='/api/block':
                uid=int(b.get('uid',0))
                if uid==u['id']:return self.js({'error':'لا يمكن حظر نفسك'},400)
                if not q('select 1 from users where id=?',(uid,),one=True):return self.js({'error':'bad'},400)
                q('insert or ignore into blocks(blocker,blocked,ts) values(?,?,?)',(u['id'],uid,time.time()))
                return self.js({'ok':1})
            if p.path=='/api/unblock':
                uid=int(b.get('uid',0))
                q('delete from blocks where blocker=? and blocked=?',(u['id'],uid));return self.js({'ok':1})
            if p.path=='/api/message/delete':
                mid=int(b.get('mid',0));mode=str(b.get('mode','me'))
                m=q('select * from messages where id=?',(mid,),one=True)
                if not m:return self.js({'error':'404'},404)
                if mode=='all':
                    if m['s']!=u['id']:return self.js({'error':'فقط المرسل يمكنه الحذف للجميع'},403)
                    q('update messages set deleted=1,body="",fid=null where id=?',(mid,))
                    if m['gid']:
                        for mb in q('select uid from group_members where gid=?',(m['gid'],)):
                            push(mb['uid'],{'type':'msg_delete','mid':mid})
                    else:
                        push(m['s'],{'type':'msg_delete','mid':mid})
                        push(m['r'],{'type':'msg_delete','mid':mid})
                else:
                    q('insert or ignore into msg_hidden(mid,uid) values(?,?)',(mid,u['id']))
                return self.js({'ok':1})
            if p.path=='/api/chat/clear':
                o=int(b.get('with',0))
                if not o or o==u['id']:return self.js({'error':'bad'},400)
                a,bb=wkey(u['id'],o)
                q('insert or replace into chat_clears(a,b,ts) values(?,?,?)',(a,bb,time.time()))
                return self.js({'ok':1})
            if p.path=='/api/group/clear':
                gid=int(b.get('gid',0))
                if not q('select 1 from group_members where gid=? and uid=?',(gid,u['id']),one=True):return self.js({'error':'bad'},400)
                q('insert or replace into group_clears(gid,uid,ts) values(?,?,?)',(gid,u['id'],time.time()))
                return self.js({'ok':1})
            if p.path=='/api/send':
                text=str(b.get('text',''))[:4000]
                reply_to=int(b.get('reply_to',0)) or None
                if 'gid' in b:
                    gid=int(b['gid'])
                    if not q('select 1 from group_members where gid=? and uid=?',(gid,u['id']),one=True):
                        return self.js({'error':'ليس عضواً'},403)
                    if not text.strip() and not b.get('fid'):return self.js({'error':'فارغ'},400)
                    self.add(u,None,text,gid=gid,reply_to=reply_to);return self.js({'ok':1})
                to=int(b.get('to',0))
                if to==u['id'] or not text.strip() or not q('select 1 from users where id=?',(to,),one=True):return self.js({'error':'طلب غير صالح'},400)
                if is_blocked(u['id'],to):return self.js({'error':'لا يمكنك مراسلة هذا المستخدم (يوجد حظر)'},403)
                self.add(u,to,text,reply_to=reply_to);return self.js({'ok':1})
            if p.path=='/api/forward':
                mid=int(b.get('mid',0))
                m=q('select * from messages where id=?',(mid,),one=True)
                if not m:return self.js({'error':'404'},404)
                has_access=False
                if m['s']==u['id'] or m['r']==u['id']:has_access=True
                elif m['gid'] and q('select 1 from group_members where gid=? and uid=?',(m['gid'],u['id']),one=True):has_access=True
                if not has_access:return self.js({'error':'403'},403)
                to=int(b.get('to',0));gid=int(b.get('gid',0)) if b.get('gid') else None
                text=str(b.get('text',m['body'] or ''))[:4000]
                if not text.strip() and not m['fid']:return self.js({'error':'فارغ'},400)
                if gid:
                    if not q('select 1 from group_members where gid=? and uid=?',(gid,u['id']),one=True):return self.js({'error':'bad'},400)
                else:
                    if to==u['id'] or not q('select 1 from users where id=?',(to,),one=True):return self.js({'error':'bad'},400)
                    if is_blocked(u['id'],to):return self.js({'error':'محظور'},403)
                f=(m['fid'],m['fname'],m['mime'],m['size']) if m['fid'] else None
                self.add(u,to if not gid else None,text,f,gid=gid)
                return self.js({'ok':1})
            if p.path=='/api/settings':
                r=q('select data from settings where uid=?',(u['id'],),one=True)
                o={**(json.loads(r['data']) if r else {}),**clean(b)}
                q('insert or replace into settings values(?,?)',(u['id'],json.dumps(o)));return self.js(o)
            if p.path=='/api/profile':
                dn=str(b.get('display_name',''))[:50];bio=str(b.get('bio',''))[:300]
                av=b.get('avatar_fid');bn=b.get('banner_fid')
                if av and not file_ok(av):return self.js({'error':'أفاتار غير موجود'},400)
                if bn and not file_ok(bn):return self.js({'error':'بانر غير موجود'},400)
                r=q('select * from profiles where uid=?',(u['id'],),one=True)
                if r:
                    q('update profiles set display_name=coalesce(nullif(?,\'\'),display_name),bio=?,avatar_fid=coalesce(?,avatar_fid),banner_fid=coalesce(?,banner_fid) where uid=?',(dn,bio,av,bn,u['id']))
                else:
                    q('insert into profiles(uid,display_name,bio,avatar_fid,banner_fid) values(?,?,?,?,?)',(u['id'],dn,bio,av,bn))
                push(u['id'],{'type':'profile'});return self.js({'ok':1})
            if p.path=='/api/sticker/del':
                q('delete from stickers where id=? and uid=?',(int(b.get('id',0)),u['id']));return self.js({'ok':1})
            if p.path=='/api/sticker/toggle':
                src=str(b.get('src_fid','')).strip()
                if not re.fullmatch(r'[0-9a-f]{32}',src):return self.js({'error':'bad'},400)
                ex=q('select * from stickers where uid=? and src_fid=?',(u['id'],src),one=True)
                if ex:q('delete from stickers where id=?',(ex['id'],));return self.js({'saved':False})
                fid=str(b.get('fid','')).strip()
                if not file_ok(fid):return self.js({'error':'bad fid'},400)
                q('insert into stickers(uid,fid,src_fid,ts) values(?,?,?,?)',(u['id'],fid,src,time.time()))
                return self.js({'saved':True})
            if p.path=='/api/sticker/send':
                gid=int(b.get('gid',0)) if b.get('gid') else None
                to=int(b.get('to',0))
                r=q('select fid from stickers where id=? and uid=?',(int(b.get('id',0)),u['id']),one=True)
                if not r:return self.js({'error':'bad'},400)
                fid=r['fid']
                if gid:
                    if not q('select 1 from group_members where gid=? and uid=?',(gid,u['id']),one=True):return self.js({'error':'bad'},400)
                    self.add(u,None,'',(fid,'sticker.png','image/png',os.path.getsize(os.path.join(UP,fid))),gid=gid)
                else:
                    if to==u['id'] or not q('select 1 from users where id=?',(to,),one=True):return self.js({'error':'bad'},400)
                    if is_blocked(u['id'],to):return self.js({'error':'محظور'},403)
                    self.add(u,to,'',(fid,'sticker.png','image/png',os.path.getsize(os.path.join(UP,fid))))
                return self.js({'ok':1})
            if p.path=='/api/groups/create':
                name=str(b.get('name',''))[:80].strip()
                if not name:return self.js({'error':'اسم مطلوب'},400)
                gid=q('insert into groups(name,owner,ts) values(?,?,?)',(name,u['id'],time.time()))
                q('insert into group_members(gid,uid,ts) values(?,?,?)',(gid,u['id'],time.time()))
                for m in b.get('members',[])[:100]:
                    try:q('insert or ignore into group_members(gid,uid,ts) values(?,?,?)',(gid,int(m),time.time()))
                    except:pass
                return self.js({'id':gid})
            if p.path=='/api/groups/add':
                gid=int(b.get('gid',0));uid=int(b.get('uid',0))
                if not q('select 1 from group_members where gid=? and uid=?',(gid,u['id']),one=True):return self.js({'error':'bad'},400)
                q('insert or ignore into group_members(gid,uid,ts) values(?,?,?)',(gid,uid,time.time()));return self.js({'ok':1})
            if p.path=='/api/groups/leave':
                gid=int(b.get('gid',0))
                q('delete from group_members where gid=? and uid=?',(gid,u['id']));return self.js({'ok':1})
            if p.path=='/api/wall/set':
                o=int(b.get('with',0));a,bb=wkey(u['id'],o)
                wall=str(b.get('wall','w1'))
                if not re.fullmatch(r'w\d|custom',wall):return self.js({'error':'bad'},400)
                q('insert or replace into conv_walls(a,b,wall,custom_fid) values(?,?,?,coalesce((select custom_fid from conv_walls where a=? and b=?),null))',(a,bb,wall,a,bb))
                push(o,{'type':'wall','with':u['id'],'wall':wall});return self.js({'ok':1})
            if p.path=='/api/wall/upload':
                o=int(b.get('with',0));du=str(b.get('data_url',''))
                m=re.match(r'data:image/[\w+.-]+;base64,(.+)',du)
                if not m:return self.js({'error':'bad'},400)
                try:data=base64.b64decode(m[1])
                except:return self.js({'error':'bad'},400)
                if len(data)>3<<20:return self.js({'error':'كبيرة'},400)
                fid=secrets.token_hex(16)
                with open(os.path.join(UP,fid),'wb') as f:f.write(data)
                a,bb=wkey(u['id'],o)
                q('insert or replace into conv_walls(a,b,wall,custom_fid) values(?,?,?,?)',(a,bb,'custom',fid))
                push(o,{'type':'wall','with':u['id'],'wall':'custom'})
                push(u['id'],{'type':'wall','with':o,'wall':'custom'});return self.js({'ok':1})
            if p.path=='/api/posts/create':
                body=str(b.get('body',''))[:1000];fid=b.get('fid')
                fname=str(b.get('fname') or b.get('name') or '')[:200]
                mime=str(b.get('mime',''));size=int(b.get('size',0))
                if not body.strip() and not fid:return self.js({'error':'فارغ'},400)
                if fid and not file_ok(fid):return self.js({'error':'ملف غير موجود'},400)
                i=q('insert into posts(uid,body,fid,fname,mime,size,ts) values(?,?,?,?,?,?,?)',(u['id'],body,fid,fname,mime,size,time.time()))
                return self.js({'id':i})
            if p.path=='/api/posts/like':
                pid=int(b.get('pid',0))
                ex=q('select 1 from post_likes where pid=? and uid=?',(pid,u['id']),one=True)
                if ex:q('delete from post_likes where pid=? and uid=?',(pid,u['id']))
                else:q('insert into post_likes(pid,uid) values(?,?)',(pid,u['id']))
                return self.js({'ok':1})
            if p.path=='/api/2fa/setup':
                if u['totp_on']:return self.js({'error':'مفعّل'},400)
                s=base64.b32encode(secrets.token_bytes(20)).decode()
                q('update users set totp=? where id=?',(s,u['id']))
                return self.js({'secret':s,'uri':f"otpauth://totp/Qchat:{quote(u['email'])}?secret={s}&issuer=Qchat"})
            if p.path in('/api/2fa/enable','/api/2fa/disable'):
                if not u['totp'] or not tv(u['totp'],g('code')):return self.js({'error':'رمز خاطئ'},400)
                q('update users set totp_on=? where id=?',(int(p.path.endswith('enable')),u['id']));return self.js({'ok':1})
            self.js({'error':'404'},404)
        except(ValueError,TypeError,json.JSONDecodeError):
            self.js({'error':'طلب غير صالح'},400)

    def upload(self,u,qs):
        n=int(self.headers.get('Content-Length',0));st='sticker' in qs
        to=int(qs.get('to',['0'])[0]);gid=int(qs.get('gid',['0'])[0]) if 'gid' in qs else None
        feed='feed' in qs
        reply_to=int(qs.get('reply',['0'])[0]) or None
        name=(os.path.basename(unquote(qs.get('name',['file'])[0])) or 'file')[:200]
        if n<=0 or n>(8<<20 if st else MAXF):return self.js({'error':'ملف غير صالح'},400)
        if not st and not feed:
            if gid:
                if not q('select 1 from group_members where gid=? and uid=?',(gid,u['id']),one=True):return self.js({'error':'bad'},400)
            else:
                if to==u['id'] or not q('select 1 from users where id=?',(to,),one=True):return self.js({'error':'bad'},400)
                if is_blocked(u['id'],to):return self.js({'error':'محظور'},403)
        fid=secrets.token_hex(16);left=n;path=os.path.join(UP,fid)
        with open(path,'wb') as f:
            while left>0:
                d=self.rfile.read(min(1<<20,left))
                if not d:break
                f.write(d);left-=len(d)
        if left:os.remove(path);return self.js({'error':'انقطع'},400)
        if st:
            # Accept ALL image formats including GIF
            mime=mimetypes.guess_type(name)[0] or ''
            if not mime.startswith('image/'):
                # Try to detect from magic bytes
                with open(path,'rb') as f:head=f.read(12)
                if head[:3]==b'\xff\xd8\xff':mime='image/jpeg'
                elif head[:8]==b'\x89PNG\r\n\x1a\n':mime='image/png'
                elif head[:6] in(b'GIF87a',b'GIF89a'):mime='image/gif'
                elif head[:4]==b'RIFF' and head[8:12]==b'WEBP':mime='image/webp'
                elif head[:2]==b'BM':mime='image/bmp'
                else:
                    os.remove(path);return self.js({'error':'ليس صورة'},400)
            return self.js({'ok':1,'id':q('insert into stickers(uid,fid,src_fid,ts) values(?,?,?,?)',(u['id'],fid,None,time.time())),'fid':fid,'mime':mime})
        mime=mimetypes.guess_type(name)[0] or 'application/octet-stream';mt=qs.get('mime',[''])[0]
        if name.startswith('voice-') and mt in('audio/mpeg','audio/mp3','audio/webm','audio/ogg','audio/mp4'):mime=mt
        if name.startswith('avatar-') or name.startswith('banner-') or feed:
            return self.js({'ok':1,'fid':fid,'mime':mime,'size':n,'name':name})
        text=qs.get('text',[''])[0][:4000]
        self.add(u,None if gid else to,text,(fid,name,mime,n),gid=gid,reply_to=reply_to)
        self.js({'ok':1,'fid':fid})

def lan_ips():
    ips=set()
    try:
        s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM);s.connect(('8.8.8.8',80))
        ips.add(s.getsockname()[0]);s.close()
    except OSError:pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(),None,socket.AF_INET):
            ips.add(info[4][0])
    except OSError:pass
    ips.discard('127.0.0.1')
    return sorted(ips)

def main():
    global TLS;init();ips=lan_ips()
    want_tls=os.environ.get('QCHAT_TLS')=='1' or os.environ.get('RENDER')=='1'
    srv=ThreadingHTTPServer(('0.0.0.0',PORT),H);srv.daemon_threads=True
    if want_tls:
        if not(os.path.exists(CRT) and os.path.exists(KEY)):
            alt='subjectAltName=DNS:localhost,IP:127.0.0.1'+(','.join(f',IP:{ip}' for ip in ips) if ips else '')
            try:subprocess.run(['openssl','req','-x509','-newkey','rsa:2048','-nodes','-keyout',KEY,'-out',CRT,'-days','3650','-subj','/CN=Qchat','-addext',alt],check=True,capture_output=True)
            except(OSError,subprocess.CalledProcessError):print('! openssl missing — HTTP only');want_tls=False
        if want_tls and os.path.exists(CRT) and os.path.exists(KEY):
            try:
                c=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);c.load_cert_chain(CRT,KEY)
                srv.socket=c.wrap_socket(srv.socket,server_side=True,do_handshake_on_connect=False);TLS=True
            except Exception as e:print(f'! TLS failed: {e}');TLS=False
    proto='https' if TLS else 'http'
    print('='*60);print(f'  Qchat v4 — {"HTTPS" if TLS else "HTTP"}  |  port {PORT}');print('='*60)
    for ip in ips:print(f'  LAN:    {proto}://{ip}:{PORT}')
    print(f'  Local:  {proto}://127.0.0.1:{PORT}')
    print('='*60)
    try:srv.serve_forever()
    except KeyboardInterrupt:print('\nShutting down.')

if __name__=='__main__':main()