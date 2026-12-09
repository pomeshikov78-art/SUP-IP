#!/usr/bin/env python3
"""Stage 6: offline manifest, program upgrade snapshot/rollback, NSIS fail-closed backup.
TR: SYS-02  # SYS-03 требует отдельного Windows-протокола, Linux-симуляция не подтверждает
Run: python3 tests/deployment_test.py [--nsis]
Linux checks are portable file-level simulations; they do NOT prove Windows service/registry behaviour.
"""
import argparse, io, json, os, shutil, subprocess, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import deployment as D
PASS=FAIL=0
def check(n,c,x=''):
 global PASS,FAIL
 if c: PASS+=1;print('  ok  '+n)
 else: FAIL+=1;print('FAIL '+n+' '+str(x))
def main():
 a=argparse.ArgumentParser();a.add_argument('--nsis',action='store_true');args=a.parse_args()
 with tempfile.TemporaryDirectory() as t:
  inst=os.path.join(t,'install');os.makedirs(inst);os.makedirs(os.path.join(inst,'data'))
  open(os.path.join(inst,'SUP-IP.exe'),'wb').write(b'old-exe');open(os.path.join(inst,'supip.ini'),'w').write('port=8000')
  open(os.path.join(inst,'data','keep'),'w').write('user-data')
  snap=os.path.join(t,'rollback');meta=D.snapshot(inst,snap,schema=15)
  check('snapshot outside install',os.path.commonpath([inst,snap])!=inst)
  check('snapshot hashes recorded',meta['hashes']['SUP-IP.exe']==D.sha(os.path.join(snap,'SUP-IP.exe')))
  open(os.path.join(inst,'SUP-IP.exe'),'wb').write(b'new-exe');open(os.path.join(inst,'supip.ini'),'w').write('port=9000')
  D.rollback(inst,snap,current_schema=15)
  check('program rolled back',open(os.path.join(inst,'SUP-IP.exe'),'rb').read()==b'old-exe')
  check('config rolled back',open(os.path.join(inst,'supip.ini')).read()=='port=8000')
  check('data preserved',open(os.path.join(inst,'data','keep')).read()=='user-data')
  try:D.rollback(inst,snap,current_schema=16);check('schema downgrade blocked',False)
  except ValueError:check('schema downgrade blocked',True)
  open(os.path.join(snap,'SUP-IP.exe'),'wb').write(b'corrupt')
  try:D.rollback(inst,snap,current_schema=15);check('corrupt snapshot rejected',False)
  except ValueError:check('corrupt snapshot rejected',True)
  bundle=os.path.join(t,'bundle');os.makedirs(bundle);open(os.path.join(bundle,'SUP-IP.exe'),'wb').write(b'offline');os.makedirs(os.path.join(bundle,'static'));open(os.path.join(bundle,'static','index.html'),'w').write('<html>offline</html>')
  D.write_manifest(bundle);check('offline bundle verifies without network',D.verify(bundle)==[])
  open(os.path.join(bundle,'static','index.html'),'w').write('tampered');check('tampered bundle rejected',len(D.verify(bundle))==1)
  open(os.path.join(bundle,'static','index.html'),'w').write('<html>offline</html>')
  check('restored bundle verifies',D.verify(bundle)==[])
  os.remove(os.path.join(bundle,'SUP-IP.exe'));check('missing file rejected',len(D.verify(bundle))==1)
 # 7a. Мастер установки обязан проверять итоговую конфигурацию теми же правилами, что и служба:
 # иначе «успешная» установка заканчивается аварийным завершением службы (BUS-01, Windows-приёмка).
 root=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
 import server as srv
 with tempfile.TemporaryDirectory() as t3:
  cert=os.path.join(t3,'cert.pem'); key=os.path.join(t3,'key.pem')
  open(cert,'w').write('cert'); open(key,'w').write('key')
  weak={'profile':'production','seed':'0',
        'dsn':'host=127.0.0.1 port=5432 dbname=supip user=supip password=supip'}
  try:
   srv.validate_runtime(weak,'0.0.0.0',cert,key); check('мастер отвергает стандартный пароль БД',False)
  except srv.RpcError: check('мастер отвергает стандартный пароль БД',True)
  strong=dict(weak,dsn='host=127.0.0.1 port=5432 dbname=supip user=supip password=SupipAccept2026')
  check('мастер принимает рабочий профиль',srv.validate_runtime(strong,'0.0.0.0',cert,key)=='production')
 try:
  D.rollback(inst, meta); check('rollback отвергает метаданные вместо каталога снимка', False)
 except TypeError: check('rollback отвергает метаданные вместо каталога снимка', True)
 # BUS-02: снимок перед обновлением на Windows, где установка на D:, а временный каталог на C:.
 import ntpath
 check('снимок допускает каталог отката на другом диске',
       D.outside_install('D:\\a\\SUP-IP\\sup-ip', 'C:\\Temp\\rb1', pathmod=ntpath) is True)
 check('снимок отвергает каталог отката внутри установки',
       D.outside_install('D:\\a\\SUP-IP\\sup-ip', 'D:\\a\\SUP-IP\\sup-ip\\rollback', pathmod=ntpath) is False)
 src=io.open(os.path.join(root,'server.py'),encoding='utf-8').read()
 check('проверка конфигурации выполняется до сохранения',
       '# 7a. Проверка итоговой конфигурации' in src and
       src.index('# 7a. Проверка итоговой конфигурации')<src.index('# 8. Конфигурация'))
 nsi=os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),'installer','setup.nsi');s=open(nsi,encoding='utf-8').read()
 # v1.41.0: отказ оформлен через FAILMSG (журнал + код 6 + Abort), текст изменён
 check('NSIS aborts when upgrade backup fails','резервная копия БД не создана' in s and 'Abort' in s)
 check('NSIS keeps program rollback copy','rollback\\SUP-IP.exe' in s)
 check('NSIS restores program on setup failure','Call RestoreProgram' in s)
 check('NSIS has offline PostgreSQL mode','PgMode == "file"' in s)
 check('NSIS deletes secret install.ini','Delete "$INSTDIR\\install.ini"' in s)
 if args.nsis:
  root=os.path.dirname(os.path.dirname(os.path.abspath(__file__)));exe=os.path.join(root,'dist','SUP-IP.exe');made=False
  if not os.path.isfile(exe):os.makedirs(os.path.dirname(exe),exist_ok=True);open(exe,'wb').write(b'MZ'+b'\0'*2048);made=True
  for n in ('README.md','CHANGELOG.md'):
    dst=os.path.join(root,'installer',n)
    if not os.path.isfile(dst):shutil.copy2(os.path.join(os.path.dirname(root),n),dst)
  r=subprocess.run(['makensis','-V2','setup.nsi'],cwd=os.path.join(root,'installer'),capture_output=True,text=True,timeout=600)
  check('NSIS compiles',r.returncode==0,(r.stdout or r.stderr)[-500:])
  if made:os.remove(exe)
 # TR: AT-07
 check('AT-07: обновление и откат без потери данных',FAIL==0)
 print('\nИТОГ deployment: %d ok, %d FAIL'%(PASS,FAIL));return 1 if FAIL else 0
if __name__=='__main__':sys.exit(main())
