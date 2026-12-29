import datetime as dt
import sys, unittest, tempfile, json
from pathlib import Path
from unittest.mock import Mock,patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import radar_pncp_cloud as r
NOW=dt.datetime(2026,12,29,10,tzinfo=r.TZ)
def item(obj="Contratação de SaaS IA omnichannel",uf="TO",mod=6,seq=23):
    return {"numeroControlePNCP":f"01677981000179-1-{seq:06d}/2026","anoCompra":2026,"sequencialCompra":seq,
     "orgaoEntidade":{"cnpj":"01677981000179"},"unidadeOrgao":{"ufSigla":uf},"modalidadeId":mod,
     "objetoCompra":obj,"dataAberturaProposta":"2026-12-20T08:00:00","dataEncerramentoProposta":"2027-01-13T09:00:00","situacaoCompraId":1}
def page(*rows,total=1):return {"data":list(rows),"totalPaginas":total}
class Fake:
    def __init__(self,responses=()):self.responses=list(responses);self.calls=[]
    def call(self,m,u,params=None,headers=None,body=None):
        self.calls.append((m,u,params,body))
        x=self.responses.pop(0) if self.responses else None
        if isinstance(x,Exception):raise x
        return x
class Tests(unittest.TestCase):
    def run_collect(self,t,state,st=None,automatic=True):
        if st is None:st=Mock();st.save.return_value="novo"
        report={}
        rc=r.collect(t,st,state,report,lambda:NOW,monotonic=lambda:0,sleep=lambda x:None,automatic=automatic)
        return rc,report,st
    def test_regional_classifier(self):
        yes=["SaaS omnichannel","OCR documentos","SSD memória RAM","Cartão de memória","Software de gestão da saúde"]
        for obj in yes:self.assertTrue(r.classificar_radar(obj)[0],obj)
        for obj in ["medicamentos hospitalares","cartão alimentação","suporte administrativo"]:self.assertFalse(r.classificar_radar(obj)[0],obj)
        self.assertEqual(r.classificar_radar("Software de gestão da saúde")[1],"MISTO")
        self.assertIsNone(r.payload(item(uf="SP"),6,{},lambda:NOW))
        a=item();a["dataEncerramentoProposta"]=None
        report={};self.assertIsNone(r.payload(a,6,report,lambda:NOW));self.assertIn(a["numeroControlePNCP"],report["pendencias_prazo_ti"])
    def test_page_and_dedup(self):
        item1=item();item2=item(seq=24)
        t=Fake([page(item1,item1,item2,total=3)])
        state={};st=Mock();st.save.side_effect=["novo","existente"]
        rc,rep,_=self.run_collect(t,state,st)
        self.assertEqual(rc,0);self.assertEqual(len(t.calls),6)
        self.assertEqual((rep["novos"],rep["existentes"],rep["candidatos"]),(1,1,2))
        self.assertEqual(st.save.call_count,2)
        self.assertEqual(state["cursor"]["TO-6"],2)
        self.assertTrue(all(c[2]["uf"] in ("TO","MA","PA") for c in t.calls))
    def test_429_stops_host_and_preserves_page(self):
        t=Fake([r.HTTPFailure(429,{"Retry-After":"120"})])
        state={"cursor":{"TO-6":5}}
        rc,rep,_=self.run_collect(t,state)
        self.assertEqual(rc,2);self.assertEqual(len(t.calls),1)
        self.assertEqual(state["cursor"]["TO-6"],5)
        self.assertEqual(state["retomar"],"TO-6")
        self.assertEqual(state["ate"],(NOW+dt.timedelta(seconds=120)).isoformat())
        t=Fake();rc,rep,_=self.run_collect(t,state,automatic=False)
        self.assertEqual(rep["estado"],"adiado_cooldown");self.assertEqual(t.calls,[])
    def test_network_circuit_bounded(self):
        t=Fake([r.NetworkFailure("timeout")]*4);state={}
        rc,rep,_=self.run_collect(t,state)
        self.assertEqual(rc,2);self.assertEqual(len(t.calls),4)
        self.assertEqual(state["retomar"],"TO-8")
        self.assertEqual(rep["consultas"][2]["estado"],"adiado")
    def test_single_transient_retry(self):
        t=Fake([r.HTTPFailure(503,{}),page()]);state={}
        rc,rep,_=self.run_collect(t,state)
        self.assertEqual(rc,0);self.assertEqual(len(t.calls),7)
        self.assertEqual(rep["consultas"][0]["estado"],"consultado")
    def test_daily_does_not_repeat(self):
        t=Fake();state={"ultima_tentativa":(NOW-dt.timedelta(minutes=10)).isoformat(),"ultimo_estado":"parcial"}
        rc,rep,_=self.run_collect(t,state)
        self.assertEqual(rc,0);self.assertEqual(rep["estado"],"adiado_sem_duplicar");self.assertEqual(rep["estado_anterior"],"parcial");self.assertEqual(t.calls,[])
    def test_persist_failure_retains_page(self):
        t=Fake([page(item(),total=4)]);st=Mock();st.save.side_effect=r.NetworkFailure("db")
        state={"cursor":{"TO-6":2}};rc,rep,_=self.run_collect(t,state,st)
        self.assertEqual(rc,2);self.assertEqual(state["cursor"]["TO-6"],2);self.assertEqual(len(t.calls),1)
    def test_store_existing_no_update(self):
        tr=Fake([[{"id":"a"}]])
        db=r.Store(tr,"https://example.supabase.co","dummy")
        self.assertEqual(db.save({"numero_controle_pncp":"abc"}),"existente");self.assertEqual([x[0] for x in tr.calls],["GET"])
    def test_store_insert_queue(self):
        tr=Fake([[],[{"id":"a"}],[{"id":"q"}]])
        db=r.Store(tr,"https://example.supabase.co","dummy")
        row={"numero_controle_pncp":"abc","status":"pendente"};self.assertEqual(db.save(row),"novo")
        self.assertEqual([x[0] for x in tr.calls],["GET","POST","GET"])
    def test_store_race_no_duplicate(self):
        tr=Fake([[],[],[{"id":"a"}]])
        self.assertEqual(r.Store(tr,"https://example.supabase.co","dummy").save({"numero_controle_pncp":"abc"}),"existente")
    def test_store_conflict_not_overwrite(self):
        tr=Fake([[],r.HTTPFailure(409,{}),[]])
        self.assertEqual(r.Store(tr,"https://example.supabase.co","dummy").save({"numero_controle_pncp":"abc"}),"conflito_identidade")
    def test_store_queue_missing_not_success(self):
        tr=Fake([[],[{"id":"a"}],[]])
        self.assertEqual(r.Store(tr,"https://example.supabase.co","dummy").save({"numero_controle_pncp":"abc"}),"novo_alerta_pendente")
    def test_state_validation(self):
        for d in [{"cursor":{"XX-6":1}},{"cursor":{"TO-6":-1}},{"retomar":"BR-6"},{"ate":"garbage"}]:
            with self.assertRaises(ValueError):r.validate_state(d)
    def test_main_complete_entrypoint(self):
        a=item()
        a["dataAberturaProposta"]=(dt.datetime.now(r.TZ)-dt.timedelta(days=1)).isoformat()
        a["dataEncerramentoProposta"]=(dt.datetime.now(r.TZ)+dt.timedelta(days=7)).isoformat()
        tr=Fake([page(a,a),[],[{"id":"a"}],[{"id":"q"}]])
        with tempfile.TemporaryDirectory() as t,patch.object(r.os,"environ",{"SUPABASE_URL":"https://example.supabase.co","SUPABASE_KEY":"dummy"}),patch.object(r,"Transport",return_value=tr),patch.object(r,"Path",side_effect=lambda name:Path(t)/name):
            self.assertEqual(r.main(),0)
            result=json.loads((Path(t)/"data/pncp_cloud_report.json").read_text())
            self.assertEqual((result["novos"],result["existentes"],result["alertas_fila_confirmados"]),(1,0,1))
            self.assertTrue((Path(t)/"data/pncp_cloud_state.json").exists())
            self.assertEqual(sum(1 for c in tr.calls if c[0]=="POST"),1)
    def test_missing_alert_rechecked_without_new_send(self):
        st=Mock();st.save.return_value="novo_alerta_pendente"
        t=Fake([page(item())]);state={}
        rc,rep,st=self.run_collect(t,state,st)
        self.assertEqual(rc,2);self.assertEqual(len(state["alertas_pendentes"]),1)
        st=Mock();st.check_alert.return_value=True
        rc,rep,_=self.run_collect(Fake(),state,st,automatic=False)
        self.assertEqual(rc,0);self.assertEqual(state["alertas_pendentes"],[])
        st.save.assert_not_called()
    def test_main_missing_secret_fails_without_network(self):
        with tempfile.TemporaryDirectory() as t,patch.object(r.os,"environ",{}),patch.object(r,"Transport") as tr,patch.object(r,"Path",side_effect=lambda name:Path(t)/name):
            self.assertEqual(r.main(),2);tr.return_value.call.assert_not_called()
            self.assertEqual(json.loads((Path(t)/"data/pncp_cloud_report.json").read_text())["estado"],"falha")
if __name__=="__main__":unittest.main()
