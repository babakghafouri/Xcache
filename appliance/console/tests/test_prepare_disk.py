import importlib.machinery
import importlib.util
import unittest
from pathlib import Path
from unittest.mock import patch
from tempfile import TemporaryDirectory

loader=importlib.machinery.SourceFileLoader("prepare_disk",str(Path(__file__).parents[1]/"xcache-prepare-disk"))
spec=importlib.util.spec_from_loader(loader.name,loader)
m=importlib.util.module_from_spec(spec)
loader.exec_module(m)

class PreparationTests(unittest.TestCase):
    def test_exact_approval(self):
        valid={"device_id":"wwn-0x1234","size_bytes":m.MIN_SIZE,"filesystem":"xfs"}
        with patch.object(m,"secure_json",return_value=valid):
            self.assertEqual(m.approval(),valid)
        for k,v in (("device_id","/dev/sda"),("device_id","wwn-0x1234-part1"),("filesystem","ntfs"),("size_bytes",1)):
            with patch.object(m,"secure_json",return_value=valid|{k:v}):
                with self.assertRaises(ValueError):
                    m.approval()

    def test_protect_root_and_cache_ancestry(self):
        d={"maj:min":"8:0","mountpoints":[None]}
        p={"maj:min":"8:1","mountpoints":["/"]}
        c={"maj:min":"8:16","mountpoints":["/mnt/lancache"]}
        s={"maj:min":"8:32","mountpoints":[None]}
        def runner(args):
            import json
            major="8:1" if args[args.index("--mountpoint")+1]=="/" else "8:16"
            return json.dumps({"filesystems":[{"maj:min":major,"fstype":"xfs"}]})
        self.assertEqual(m.protected([(d,None),(p,d),(c,None),(s,None)],runner),{"8:0","8:1","8:16"})
        with self.assertRaises(ValueError): m.protected([(d,None),(p,d),(s,None)],runner)

    def test_mount_entry_never_arbitrary_paths(self):
        uuid="12345678-0000-0000-0000-000000000001"
        entry=m.mount_entry(uuid,Path("/mnt/xcache-prepared")/uuid,"xfs")
        self.assertIn(b"UUID="+uuid.encode(),entry)
        self.assertIn(b"nofail",entry)
        with self.assertRaises(ValueError): m.mount_entry(uuid,Path("/mnt/spare disk"),"xfs")
        with self.assertRaises(ValueError): m.mount_entry("invalid",Path("/mnt/spare"),"xfs")

    def test_preflight_guards(self):
        approved={"device_id":"wwn-0x1234","size_bytes":m.MIN_SIZE,"filesystem":"ext4"}
        class Link:
            def is_symlink(self): return True
            def resolve(self,strict=False): return Path("/dev/sdb")
            def __str__(self): return "/dev/disk/by-id/wwn-0x1234"
        class ByID:
            def __truediv__(self,other): return Link()
        row={"path":"/dev/sdb","maj:min":"8:16","type":"disk","size":m.MIN_SIZE,"mountpoints":[None],"ro":False,"rm":False}
        args={"runner":lambda *a,**k:str(m.MIN_SIZE),"identify":lambda p:"8:16",
              "holders":lambda n:False,"probe":lambda p,r:True,"protect":lambda r,fn:set()}
        with patch.object(m,"BY_ID",ByID()):
            plan=m.preflight(approved,inventory=lambda r:[(row,None)],**args)
            self.assertEqual(plan["filesystem"],"ext4")
            for bad in ({"children":[{}]},{"mountpoints":["/other"]},{"fstype":"xfs"},{"uuid":"existing"},{"type":"part"},{"ro":True},{"rm":True}):
                with self.assertRaises(ValueError):
                    m.preflight(approved,inventory=lambda r:[(row|bad,None)],**args)
            for unsafe in ({"holders":lambda n:True},{"probe":lambda p,r:False},{"protect":lambda r,fn:{"8:16"}}):
                with self.assertRaises(ValueError):
                    m.preflight(approved,inventory=lambda r:[(row,None)],**(args|unsafe))


    def test_remote_requires_separate_approval(self):
        valid={"device_id":"wwn-0x1234","size_bytes":m.MIN_SIZE,"filesystem":"xfs"}
        with patch.object(m,"secure_json",return_value=valid):
            with self.assertRaises(ValueError): m.approval(remote=True)
        with patch.object(m,"secure_json",return_value=valid|{"remote":True}):
            self.assertTrue(m.approval(remote=True)["remote"])

    def test_remote_one_use_exact_scope(self):
        from contextlib import nullcontext
        import json
        with TemporaryDirectory() as work:
            runtime=Path(work)
            plan={"device_id":"wwn-0x1234","kernel_path":"/dev/sdb","path":"/dev/disk/by-id/wwn-0x1234",
                  "major":"8:16","filesystem":"xfs","size_bytes":m.MIN_SIZE}
            ran=[]; approvals=[]; clock=[100]
            def config(remote=False):
                self.assertTrue(remote)
                return {"remote":True}
            def planner(_):
                return plan.copy()
            def executor(value,*,planner):
                self.assertEqual(value,planner())
                ran.append(value)
                return {"verified":True,"cache_enrolled":False}
            kw=dict(euid=0,config=config,planner=planner,executor=executor,locker=nullcontext,
                    runtime=runtime,clock=lambda:clock[0],reader=lambda p:json.loads(p.read_text()),
                    consume_approval=lambda:approvals.append(True))
            def dispatch(request): return m.json_dispatch(request,**kw)
            self.assertTrue(dispatch({"op":"status"})["status"]["available"])
            with self.assertRaises(ValueError): dispatch({"op":"preview","device":"/dev/sda"})
            preview=dispatch({"op":"preview"})["preview"]
            with self.assertRaises(ValueError):
                dispatch({"op":"apply","token":preview["token"],"confirmation":"WRONG"})
            with self.assertRaises((ValueError,FileNotFoundError)):
                dispatch({"op":"apply","token":preview["token"],"confirmation":preview["confirmation"]})
            self.assertFalse(ran)
            preview=dispatch({"op":"preview"})["preview"]
            plan["size_bytes"]+=1
            with self.assertRaises(ValueError):
                dispatch({"op":"apply","token":preview["token"],"confirmation":preview["confirmation"]})
            self.assertFalse(ran)
            preview=dispatch({"op":"preview"})["preview"]
            self.assertTrue(dispatch({"op":"apply","token":preview["token"],"confirmation":preview["confirmation"]})["result"]["verified"])
            self.assertEqual(len(ran),1)
            self.assertEqual(approvals,[True])
            with self.assertRaises((ValueError,FileNotFoundError)):
                dispatch({"op":"apply","token":preview["token"],"confirmation":preview["confirmation"]})

if __name__=="__main__":
    unittest.main()
