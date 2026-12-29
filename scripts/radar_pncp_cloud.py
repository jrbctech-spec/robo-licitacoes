#!/usr/bin/env python3
"""Radar PNCP regional na nuvem: coleta incremental, cadastro pendente e alerta durável.
Sem navegador, sem API privada, sem proposta, lance, edição de registros existentes ou envio direto.
"""
from __future__ import annotations
import datetime as dt
import json, os, re, sys, time, unicodedata, math
from pathlib import Path
from typing import Tuple
from zoneinfo import ZoneInfo
from email.utils import parsedate_to_datetime
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.error import HTTPError, URLError

TZ=ZoneInfo("America/Araguaina")
API="https://www.pncp.gov.br/api/consulta/v1/contratacoes/proposta"
PRIORIDADE=("TO","MA","PA")
MODS={6:"Pregão Eletrônico",8:"Dispensa Eletrônica"}
PAIRS=tuple((uf,mod) for uf in PRIORIDADE for mod in MODS)


TERMOS_BLOQUEADOS = [
    # Saúde / Médico / Laboratorial / Odonto
    "médic", "medic", "hospitalar", "saúde", "saude", "odontol", "farmác", "farmac",
    "laborat", "reagente", "microscópio", "purificador", "bebedouro",
    # Vestuário / Merenda / Alimentos
    "vestuário", "vestuario", "fantasia", "uniforme", "merenda", "alimento", "alimentação", "alimentacao",
    "refeição", "refeicao", "auxílio-alimentação", "auxilio alimentação", "vale alimentação", "vale refeição",
    "cartão", "cartao", "coffee break", "buffet",
    # Limpeza / Portaria / Conservação / Veículos / Combustíveis
    "limpeza", "conservação", "conservacao", "asfalto", "pavimentação", "combustível", "combustivel",
    "veículo", "veiculo", "veículos", "ambulânc", "ambulanc", "automot", "mecânic", "mecanic", "pneu",
    # Climatização / Refrigeração
    "ar condicionado", "ar-condicionado", "climatiz", "refrigeração", "refrigeracao",
    # Obras civis / Predial
    "alvenaria", "reforma predial", "vigilância armada", "portaria", "copeiragem", "coleta de lixo", "obras civis", "engenharia civil",
    # Eventos / Festas
    "tenda", "tendas", "palco", "palcos", "rally", "festividade", "festa", "festas", "show", "shows", "ornamentação", "decoracao", "decoração",
    # Papelaria / Expediente / Gráfica pura
    "material de expediente", "papelaria", "impressos gráficos", "impressos graficos", "container", "epi", "epis"
]

BLOQUEIO_INFRA_SUPORTE_NAO_TI = [
    r"\binfraestrutura\s+(urbana|vi[áa]ria|predial|civil|de\s+eventos|tur[íi]stica|esportiva|escolar|hidr[áa]ulica|el[ée]trica)\b",
    r"\bsuporte\s+(administrativo|operacional|pedag[oó]gico|log[íi]stico|jur[íi]dico|financeiro|psicol[oó]gico|nutricional|social)\b",
    r"\bmanuten[çc][ãa]o\s+(das?\s+atividades?|das?\s+rotinas?|das?\s+a[çc][õo]es|da\s+frota|de\s+ve[íi]culos?|predial|de\s+vias?|da\s+secretaria|do\s+setor|dos\s+trabalhos?)\b"
]

PADROES_SERVICO = [
    r"\b(presta[çc][ãa]o de servi[çc]os?|contrata[çc][ãa]o de empresa especializada|contrata[çc][ãa]o de servi[çc]os?|servi[çc]os? t[ée]cnicos?|servi[çc]os? especializados?|servi[çc]os? continuados?)\b",
    r"\b(manuten[çc][ãa]o preventiva|manuten[çc][ãa]o corretiva|manuten[çc][ãa]o de|manuten[çc][ãa]o em|reparo|conserto|assist[êe]ncia t[ée]cnica)\b",
    r"\b(suporte( t[ée]cnico)?|helpdesk|service desk|sustenta[çc][ãa]o)\b",
    r"\b(instala[çc][ãa]o|implanta[çc][ãa]o|configura[çc][ãa]o|ativa[çc][ãa]o)\b",
    r"\b(loca[çc][ãa]o|aluguel|outsourcing)\b",
    r"\b(cabeamento estruturado|lan[çc]amento de cabos?|conectoriza[çc][ãa]o|fus[ãa]o de fibra)\b",
    r"\b(recarga|remanufatura de cartuchos?|remanufatura de toners?)\b",
    r"\b(treinamento|capacita[çc][ãa]o( em inform[áa]tica)?)\b",
    r"\b(fornecer e instalar|fornecimento e instala[çc][ãa]o|fornecimento com instala[çc][ãa]o|implanta[çc][ãa]o de rede|instala[çc][ãa]o de rede)\b",
    r"\b(material e servi[çc]o|pe[çc]as e servi[çc]o)\b"
]

PADROES_CNAE = [
    # 95.11-8-00: Computadores, Periféricos e Hardware
    r"\b(computador|computadores|notebook|notebooks|desktop|desktops|servidor\b(?!s?\s+(efetivo|tempor[áa]rio|p[úu]blico|do\s+poder|da\s+prefeitura|da\s+c[âa]mara|da\s+secretaria|municipa|estadua|federa))|nobreak|nobreaks|impressora|impressoras|multifuncional|multifuncionais|scanner|scanners|hardware|perif[ée]ricos?)\b",
    # 47.51-2-02: Suprimentos de Impressão e Peças de Informática
    r"\b(toner|toners|cartucho|cartuchos|suprimentos? de inform[áa]tica|pe[çc]as? de inform[áa]tica)\b",
    # 95.12-6-00 e 61.90-6-99: Telecom, Redes, Conectividade e Infraestrutura de TI
    r"\b(rede l[óo]gica|rede de dados|cabeamento estruturado|fibra [oó]ptica|switch|switches|roteador|roteadores|rack 19|patch panel|access point|infraestrutura tecnol[oó]gica|infraestrutura de ti)\b",
    r"\b(telefonia|pabx|central telef[ôo]nica|radiocomunica[çc][ãa]o|interfonia)\b",
    # CFTV / Segurança Eletrônica
    r"\b(cftv|c[âa]meras? de seguran[çc]a|c[âa]meras? ip|seguran[çc]a eletr[ôo]nica|monitoramento eletr[ôo]nico|dvr|nvr)\b",
    # 47.53-9-00: Áudio e Vídeo
    r"\b([áa]udio e v[íi]deo|videoconfer[êe]ncia|sonoriza[çc][ãa]o|podcast)\b",
    # 77.33-1-00: Outsourcing / Locação
    r"\b(outsourcing de impress[ãa]o|loca[çc][ãa]o de computadores?|loca[çc][ãa]o de impressoras?|loca[çc][ãa]o de equipamentos de ti)\b",
    # 85.99-6-03: Sistemas, TI e Suporte
    r"\b(sistema de gest[ãa]o|software web|treinamento em inform[áa]tica|ferramentas de ti|certificado digital|ti|inform[áa]tica|tecnologia da informa[çc][ãa]o)\b"
]

CONTEXTOS_TI_OBRIGATORIOS = [
    r"\b(tecnol[oó]gica|tecnologia da informa[çc][ãa]o|ti|tic|inform[áa]tica)\b",
    r"\b(computador|computadores|notebook|notebooks|desktop|desktops|servidor|servidores|nobreak|nobreaks)\b",
    r"\b(impressora|impressoras|multifuncional|multifuncionais|scanner|scanners|toner|toners|cartucho|cartuchos)\b",
    r"\b(rede de dados|rede l[óo]gica|cabeamento estruturado|fibra [oó]ptica|switch|switches|roteador|roteadores|patch panel|access point|rack 19)\b",
    r"\b(hardware|perif[ée]ricos?|software|sistemas? web|sistema de gest[ãa]o|helpdesk|service desk)\b",
    r"\b(cftv|c[âa]meras? ip|c[âa]meras? de seguran[çc]a|seguran[çc]a eletr[ôo]nica|dvr|nvr|videoconfer[êe]ncia|sonoriza[çc][ãa]o)\b"
]

def legado(objeto: str) -> Tuple[bool, str, str]:
    """
    Avalia se uma dispensa atende aos CNAEs da JRBC TECH.
    Retorna: (compativel, categoria, motivo)
      categoria: 'SERVICO', 'PRODUTO' ou 'MISTO'
    """
    texto = (objeto or "").lower()

    # 1. Bloqueio por lista negra
    for b in TERMOS_BLOQUEADOS:
        if re.search(r"\b" + re.escape(b) + r"\b", texto, re.IGNORECASE) or b in texto:
            return False, "BLOQUEADO", f"Termo bloqueado encontrado: {b}"

    # 2. Bloqueio de suporte / infraestrutura de outros setores
    if any(re.search(p, texto, re.IGNORECASE) for p in BLOQUEIO_INFRA_SUPORTE_NAO_TI):
        return False, "BLOQUEADO", "Infraestrutura ou suporte não relacionado a TI"

    # 3. Se contiver 'infraestrutura' ou 'suporte', exige contexto explícito de TI
    tem_infra_suporte = bool(re.search(r"\b(infraestrutura|suporte)\b", texto, re.IGNORECASE))
    if tem_infra_suporte and not any(re.search(p, texto, re.IGNORECASE) for p in CONTEXTOS_TI_OBRIGATORIOS):
        return False, "BLOQUEADO", "Termo genérico sem contexto de TI"

    # 4. Verifica compatibilidade com algum CNAE de TI / Telecom / Segurança / Suprimentos
    tem_cnae = any(re.search(p, texto, re.IGNORECASE) for p in PADROES_CNAE)
    if not tem_cnae:
        return False, "FORA_ESCOPO", "Objeto não corresponde aos CNAEs de TI/Infraestrutura da JRBC TECH"

    # 5. Classificação da Categoria
    tem_servico = any(re.search(p, texto, re.IGNORECASE) for p in PADROES_SERVICO)
    e_compra_pura = bool(re.search(r"^\s*(\[.*?\]\s*-\s*)?(aquisi[çc][ãa]o|compra|fornecimento)\b", texto, re.IGNORECASE))

    if tem_servico and not e_compra_pura:
        categoria = "SERVICO"
    elif tem_servico and e_compra_pura:
        categoria = "MISTO"
    else:
        categoria = "PRODUTO"

    return True, categoria, "Compatível com CNAEs da JRBC TECH"

def normalize(text):
    return unicodedata.normalize("NFKD", str(text or "")).encode("ascii","ignore").decode().lower()

EVIDENCIAS = {
 "software_saas": r"\b(?:saas|software(?:s)?|licenc(?:a|as|iamento)\s+(?:de\s+)?(?:uso\s+(?:de\s+)?)?(?:software|sistema|plataforma)|plataforma\s+(?:digital|tecnologica|de\s+atendimento|de\s+gestao)|omnichannel|omni[ -]channel|inteligencia artificial|chatbot(?:s)?|automacao\s+(?:de\s+)?(?:processos|atendimento|fluxos)|software como servico|sistema[s]?\s+(?:informatizado[s]?|de gestao|web)|crm|itsm|erp)\b",
 "documentos_ocr": r"\b(?:ocr|reconhecimento\s+optico\s+de\s+caracteres|digitalizac(?:ao|oes)\s+de\s+(?:documentos|acervos|processos)|gestao\s+eletronica\s+de\s+documentos|scanner(?:s)?)\b",
 "hardware_armazenamento": r"\b(?:ssd[s]?|nvme|hdd[s]?|disco[s]?\s+rigido[s]?|memoria[s]?\s+(?:ram|ddr[345]|sodimm|dim[m]?)|ddr[345]|cartao\s+de\s+memoria|microsd|pendrive[s]?|pen drive[s]?|placa[s]?\s+(?:mae|de video|de rede)|processador(?:es)?|fonte[s]?\s+de\s+alimentacao\s+(?:atx|de computador)|monitor(?:es)?\s+(?:de video|de computador|lcd|led|full hd))\b",
 "infraestrutura_ti": r"\b(?:computador(?:es)?|notebook[s]?|desktop[s]?|servidor(?:es)?\s+(?:de rede|de dados|de arquivos|de aplicacao|fisico[s]?|virtual|rack)|nobreak[s]?|impressora[s]?|multifuncional(?:is)?|toner[s]?|cartucho[s]?|hardware|periferico[s]?|cabeamento estruturado|rede[s]?\s+(?:logica[s]?|de dados|de computadores)|fibra optica|switch(?:es)?|roteador(?:es)?|rack\s*19|patch panel|access point|infraestrutura de ti|suporte tecnico de ti|helpdesk|service desk|cftv|camera[s]?\s+(?:de seguranca|ip)|dvr|nvr|videoconferencia|telefonia|pabx|tecnologia da informacao|informatica|seguranca eletronica)\b",
}

SETORES = {
 "saude":r"\b(?:saude|medic[oa]s?|medicamentos?|hospitalar(?:es)?|odontolog\w*|farmac\w*|laborator\w*|reagentes?)\b",
 "alimentacao":r"\b(?:alimentos?|alimentacao|merenda|refeicoes?|cartao|cartoes|buffet|coffee break)\b",
 "predial_limpeza":r"\b(?:limpeza|conservacao|portaria|copeiragem|vigilancia armada|alvenaria|reforma predial|obras civis|engenharia civil|ar condicionado|climatiz\w*|refrigeracao)\b",
 "veiculos":r"\b(?:veiculo[s]?|frota|combustivel|combustiveis|pneu[s]?|automotiv\w*|pavimentacao|asfalto)\b",
 "outro_setor":r"\b(?:uniformes?|vestuario|papelaria|material de expediente|epi[s]?|eventos?|palcos?|tendas?|ornamentacao)\b",
 "suporte_nao_ti":r"\b(?:suporte\s+(?:administrativo|pedagogico|logistico|juridico|financeiro|psicologico|nutricional|social)|infraestrutura\s+(?:urbana|viaria|predial|civil|esportiva|escolar|hidraulica|eletrica))\b",
}

SERVICOS=r"\b(?:prestacao de servicos?|contratacao de (?:empresa especializada|servicos?)|servico[s]? tecnico[s]?|locacao|aluguel|outsourcing|manutencao|reparo|instalacao|implantacao|configuracao|sustentacao|licenciamento|assinatura|saas|digitalizacao|ocr|treinamento|suporte tecnico|helpdesk|service desk|omnichannel)\b"

COMPRA=r"^\s*(?:\[.*?\]\s*-\s*)?(?:aquisicao|compra|fornecimento)\b"

def classificar_radar(objeto):
    txt=normalize(objeto)
    achados=[k for k,p in EVIDENCIAS.items() if re.search(p,txt)]
    # "Cartão de memória" e "fonte de alimentação" são componentes de TI.
    contexto_setor=re.sub(r"\b(?:cartao de memoria|cartoes de memoria|fonte[s]? de alimentacao)\b"," ",txt)
    setores=[k for k,p in SETORES.items() if re.search(p,contexto_setor)]
    ok, categoria, _ = legado(objeto)
    # O legado aprova seu escopo antigo inalterado. Expansão exige TI explícita,
    # nunca apenas setor, "suporte", "infraestrutura" ou palavra curta.
    if not achados and not ok:
        return False,"FORA_ESCOPO","sem_evidencia_ti"
    if setores and achados:
        return True,"MISTO","revisao_humana:"+",".join(setores)
    if not achados:
        return ok,categoria,"legado_aderente"
    serv=bool(re.search(SERVICOS,txt))
    compra=bool(re.search(COMPRA,txt))
    if serv and compra: categoria="MISTO"
    elif serv: categoria="SERVICO"
    elif ok: categoria=categoria
    else: categoria="PRODUTO"
    return True,categoria,"ti_explicita:"+",".join(achados)

OFICIAIS=("compras.gov.br","comprasnet.gov.br","cnetmobile.estaleiro.serpro.gov.br")

OUTROS={"siga.to.gov.br":"SIGA_TO","bllcompras.com":"BLL","bll.org.br":"BLL","bnc.org.br":"BNC","bnccompras.com":"BNC","licitanet.com.br":"LICITANET","portaldecompraspublicas.com.br":"PORTAL_COMPRAS_PUBLICAS","licitacoes-e.com.br":"LICITACOES_E","comprasbr.com.br":"COMPRAS_BR","licitama.com.br":"OUTRO_PORTAL","licitamaisbrasil.com.br":"OUTRO_PORTAL"}

def origem_url(url):
    if not isinstance(url,str) or not url.strip() or any(c.isspace() for c in url.strip()):return "NAO_CONFIRMADO"
    try:
        p=urlsplit(url.strip());h=(p.hostname or "").lower().rstrip(".")
        if p.scheme not in ("https","http") or p.username or p.password or p.port not in (None,80,443):return "NAO_CONFIRMADO"
    except ValueError:return "NAO_CONFIRMADO"
    def match(d):return h==d or h.endswith("."+d)
    # Mesmo URL oficial deve efetivamente vir do link de origem do certame.
    if any(match(d) for d in OFICIAIS):return "COMPRAS_GOV"
    for d,v in OUTROS.items():
        if match(d):return v
    return "NAO_CONFIRMADO"

def controle_pncp(item):
    s=str(item.get("numeroControlePNCP") or item.get("numero_controle_pncp") or "")
    return s if re.fullmatch(r"[0-9A-Z]{14}-1-\d{6}/\d{4}",s,re.I) else None

def date(v):
    try:
        d=dt.datetime.fromisoformat(str(v).replace("Z","+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=TZ)
    except (TypeError,ValueError):return None

def metric(report,reason):
    if report is not None:
        counts=report.setdefault("motivos_triagem",{})
        counts[reason]=counts.get(reason,0)+1

def payload(item,mod,report=None,clock=None):
    obj=item.get("objetoCompra") or ""
    now=(clock or (lambda:dt.datetime.now(TZ)))()
    end=date(item.get("dataEncerramentoProposta"))
    start=date(item.get("dataAberturaProposta"))
    control=controle_pncp(item)
    unit=item.get("unidadeOrgao") or {}
    org=item.get("orgaoEntidade") or {}
    uf=unit.get("ufSigla")
    if uf not in PRIORIDADE:metric(report,"uf_fora_escopo");return None
    if not control:metric(report,"controle_invalido");return None
    cnpj=org.get("cnpj");year=item.get("anoCompra");seq=item.get("sequencialCompra")
    if not all((cnpj,year,seq)):metric(report,"identidade_incompleta");return None
    try:expected=f"{cnpj}-1-{int(seq):06d}/{year}"
    except (ValueError,TypeError):metric(report,"identidade_invalida");return None
    if control.upper()!=expected.upper():metric(report,"identidade_divergente");return None
    control=control.upper()
    codigo_modalidade=item.get("modalidadeId")
    try: codigo_modalidade=int(codigo_modalidade)
    except (TypeError,ValueError): metric(report,"modalidade_invalida");return None
    if codigo_modalidade not in MODS or codigo_modalidade!=mod:metric(report,"modalidade_divergente");return None
    situacao=item.get("situacaoCompraId")
    if situacao is not None and str(situacao)!="1":metric(report,"situacao_nao_divulgada");return None
    ok,category,reason=classificar_radar(obj)
    if not end:
        metric(report,"prazo_ausente")
        if ok and report is not None:
            # Evidência pública pendente de prazo, não candidata ativa.
            report.setdefault("pendencias_prazo_ti",{})[control]={"uf":uf,"objeto":obj,"motivo_ti":reason,
                "estado":"PENDENTE_PRAZO_FONTE_OFICIAL","link_pncp":f"https://www.pncp.gov.br/app/editais/{cnpj}/{year}/{seq}"}
        return None
    if end<=now:metric(report,"prazo_encerrado");return None
    if start and start>now:metric(report,"prazo_ainda_nao_aberto");return None
    metric(report,reason)
    if not ok:return None
    modalidade=MODS[codigo_modalidade]
    origem=item.get("linkSistemaOrigem")
    portal=origem_url(origem)
    uasg=unit.get("codigoUnidade") if portal=="COMPRAS_GOV" else None
    uasg=str(uasg) if uasg is not None and str(uasg).isdigit() and 5<=len(str(uasg))<=6 else None
    return {"numero_controle_pncp":control,"numero_pregao":str(item.get("numeroCompra") or control),
      "numero_uasg":uasg,"orgao_nome":org.get("razaoSocial") or "Órgão público","uf":uf,
      "municipio":unit.get("municipioNome"),"objeto":obj,"modalidade":modalidade,
      "valor_estimado":item.get("valorTotalEstimado"),"link_edital":f"https://www.pncp.gov.br/app/editais/{cnpj}/{year}/{seq}",
      "data_abertura":start.isoformat() if start else None,"data_encerramento":end.isoformat(),
      "portal":portal,"url_sala_disputa":origem if isinstance(origem,str) and portal!="NAO_CONFIRMADO" else None,"tipo_contratacao":category,"prioridade":"ALTA" if uf in PRIORIDADE and category=="PRODUTO" else "MEDIA",
      "status":"pendente","status_analise":"pendente"}

def retry_delay(header, now, strikes):
    """Aceita Retry-After em segundos ou data HTTP; fallback crescente e limitado."""
    fallback=min(7200,900*(2**min(max(strikes-1,0),3)))
    if header is None:return fallback
    header=str(header).strip()
    try:
        if re.fullmatch(r"[0-9]+",header):
            delay=int(header)
        else:
            target=parsedate_to_datetime(header)
            if target.tzinfo is None:target=target.replace(tzinfo=dt.timezone.utc)
            delay=(target-now).total_seconds()
        # Um mínimo de 60s evita laço de reenvio mesmo quando a data já venceu.
        return max(60,delay)
    except (TypeError,ValueError,OverflowError):return fallback

class NetworkFailure(RuntimeError):
    pass
class HTTPFailure(RuntimeError):
    def __init__(self,status,headers):
        super().__init__(f"HTTP {status}")
        self.status=status
        self.headers=headers

class NoRedirect(HTTPRedirectHandler):
    # Não transmitir autorização à URL de redirecionamento.
    def redirect_request(self,*args,**kwargs):
        return None
class Transport:
    def __init__(self):
        self.opener=build_opener(NoRedirect())
    def call(self,method,url,params=None,headers=None,body=None):
        if params:url+="?"+urlencode(params)
        req=Request(url,data=json.dumps(body).encode() if body is not None else None,
                    headers=headers or {},method=method)
        try:
            with self.opener.open(req,timeout=12) as r:
                if r.status==204:return None
                return json.loads(r.read())
        except HTTPError as e:raise HTTPFailure(e.code,e.headers) from None
        except (URLError,TimeoutError,ConnectionError,OSError) as e:
            raise NetworkFailure(type(e).__name__) from None

def atomic(path,data):
    path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data,ensure_ascii=False,indent=2)+"\n")
    os.chmod(tmp,0o600);tmp.replace(path)

def validate_state(data):
    if not isinstance(data,dict):raise ValueError("estado inválido")
    keys={f"{u}-{m}" for u,m in PAIRS}
    for key,page in data.get("cursor",{}).items():
        if key not in keys or type(page) is not int or not 1<=page<=10000:
            raise ValueError("cursor inválido")
    for key in ("ate","ultima_tentativa"):
        if data.get(key) and not date(data[key]):raise ValueError("horário inválido")
    if data.get("retomar") and data["retomar"] not in keys:raise ValueError("retomada inválida")
    if not 0<=int(data.get("consecutivos",0))<=1000:raise ValueError("backoff inválido")
    pending=data.get("alertas_pendentes",[])
    if not isinstance(pending,list) or len(pending)>1000 or any(not isinstance(x,str) or not re.fullmatch(r"[0-9A-Z]{14}-1-\d{6}/\d{4}",x) for x in pending):raise ValueError("pendências inválidas")
    return data

class Store:
    """Usa somente API REST e chave já existente; não faz PATCH nem upsert merge."""
    def __init__(self,transport,url,key):
        parsed=urlsplit(url)
        if parsed.scheme!="https" or not parsed.hostname or not parsed.hostname.endswith(".supabase.co") or parsed.username or parsed.password or parsed.path not in ("","/") or parsed.query or parsed.fragment or not key:
            raise ValueError("configuração Supabase inválida")
        self.t=transport;self.root=url.rstrip("/")+"/rest/v1/"
        self.h={"apikey":key,"Authorization":"Bearer "+key,"Content-Type":"application/json","Accept":"application/json"}
    def get(self,table,params):
        return self.t.call("GET",self.root+table,params=params,headers=self.h)
    def find(self,control):
        rows=self.get("licitacoes",{"numero_controle_pncp":"eq."+control,"select":"id","limit":1})
        if not isinstance(rows,list):raise ValueError("consulta inválida")
        return rows[0]["id"] if rows else None
    def check_alert(self,control):
        rid=self.find(control)
        if not rid:return False
        queued=self.get("jrbc_alertas_licitacoes",{"licitacao_id":"eq."+rid,"select":"id","limit":1})
        return isinstance(queued,list) and bool(queued)
    def save(self,row):
        control=row["numero_controle_pncp"]
        if self.find(control):return "existente"
        try:
            rows=self.t.call("POST",self.root+"licitacoes",params={"on_conflict":"numero_controle_pncp"},
                 headers={**self.h,"Prefer":"resolution=ignore-duplicates,return=representation"},body=row)
        except HTTPFailure as e:
            if e.status==409:
                # Outro índice único (UASG/pregão) nunca é sobreposto.
                if self.find(control):return "existente"
                return "conflito_identidade"
            raise
        if not rows:
            if self.find(control):return "existente"
            raise ValueError("insert sem confirmação")
        rid=rows[0]["id"]
        # Trigger AFTER INSERT deve enfileirar o alerta. Não duplicar Telegram.
        try:
            queued=self.get("jrbc_alertas_licitacoes",{"licitacao_id":"eq."+rid,"select":"id","limit":1})
            if not isinstance(queued,list) or not queued:return "novo_alerta_pendente"
        except (NetworkFailure,HTTPFailure,ValueError,KeyError):return "novo_alerta_pendente"
        return "novo"

def collect(transport,store,state,report,clock,monotonic=time.monotonic,sleep=time.sleep,save_state=lambda s:None,automatic=True):
    """Máx. 1 página por par, 1 tentativa adicional para erro transitório, 8min global."""
    report.update(estado="iniciado",consultas=[],motivos_triagem={},candidatos=0,novos=0,existentes=0,
                  alertas_fila_confirmados=0,alertas_pendentes=[],conflitos_identidade=[],erros=[])
    now=clock();last=date(state.get("ultima_tentativa"))
    # O diário permanece redundância; não refazer imediatamente varredura horária.
    if automatic and last and dt.timedelta(0)<=now-last<dt.timedelta(minutes=45):
        report.update(estado="adiado_sem_duplicar",ultima_tentativa=last.isoformat(),
                      estado_anterior=state.get("ultimo_estado","iniciado"))
        return 0
    until=date(state.get("ate"))
    if until and now<until:
        report.update(estado="adiado_cooldown",retomar_apos=until.isoformat(),
                      estado_anterior=state.get("ultimo_estado","parcial"))
        return 0
    began=monotonic();state["ultima_tentativa"]=now.isoformat();state["ultimo_estado"]="iniciado"
    cursor=state.setdefault("cursor",{});save_state(state)
    # Revalidar até 5 pendências da fila, sem reenviar mensagens.
    pending=set(state.get("alertas_pendentes",[]))
    for control in sorted(pending)[:5]:
        try:
            if store.check_alert(control):pending.remove(control)
            else:report["erros"].append({"controle":control,"categoria":"alerta_pendente_anterior"})
        except (NetworkFailure,HTTPFailure,ValueError,KeyError,TypeError):
            report["erros"].append({"controle":control,"categoria":"consulta_fila"})
    state["alertas_pendentes"]=sorted(pending);save_state(state)
    pairs=list(PAIRS);keys=[f"{u}-{m}" for u,m in pairs]
    if state.get("retomar") in keys:
        i=keys.index(state["retomar"]);pairs=pairs[i:]+pairs[:i]
    known=set();consecutive=0;strikes=int(state.get("consecutivos",0));stopped=False
    for uf,mod in pairs:
        key=f"{uf}-{mod}";page=cursor.get(key,1)
        stat={"uf":uf,"modalidade":mod,"pagina":page,"retornados":0,"proxima_pagina":page}
        report["consultas"].append(stat)
        if stopped or monotonic()-began>=420:
            stat["estado"]="adiado";continue
        try:
            data=None
            for attempt in range(2):
                try:
                    data=transport.call("GET",API,params={"dataFinal":(clock()+dt.timedelta(days=30)).strftime("%Y%m%d"),"codigoModalidadeContratacao":mod,"pagina":page,"tamanhoPagina":50,"uf":uf},headers={"Accept":"application/json","User-Agent":"JRBC-Tech-Licitacoes/2.0 (contato@jrbctech.com.br)"})
                    break
                except HTTPFailure as exc:
                    if exc.status==429 or exc.status not in (500,502,503,504) or attempt:raise
                    sleep(2)
                except NetworkFailure:
                    if attempt:raise
                    sleep(2)
            if data is None:rows=[];total=page
            else:
                rows=data["data"];total=int(data["totalPaginas"])
                if rows is None and data.get("totalRegistros")==0:rows=[]
                if not isinstance(rows,list) or not all(isinstance(r,dict) for r in rows):raise ValueError("resposta inválida")
            stat["retornados"]=len(rows);stat["estado"]="consultado";consecutive=0
        except (NetworkFailure,HTTPFailure,ValueError,KeyError,TypeError) as exc:
            category="rate_limited" if isinstance(exc,HTTPFailure) and exc.status==429 else "falha_consulta"
            stat["estado"]=category
            report["erros"].append({"par":key,"pagina":page,"categoria":category,"tipo":type(exc).__name__})
            consecutive+=1
            if category=="rate_limited" or consecutive>=2:
                strikes+=1; header=exc.headers.get("Retry-After") if category=="rate_limited" else None
                delay=retry_delay(header,clock(),strikes)
                try:until=clock()+dt.timedelta(seconds=delay)
                except OverflowError:until=dt.datetime.max.replace(tzinfo=dt.timezone.utc)
                state.update(ate=until.isoformat(),retomar=key,consecutivos=min(strikes,1000))
                stopped=True;save_state(state)
            continue
        complete=True
        for item in rows:
            if monotonic()-began>=420:
                complete=False;report["erros"].append({"par":key,"pagina":page,"categoria":"orcamento_tempo"});stopped=True;break
            try:candidate=payload(item,mod,report,clock)
            except (ValueError,TypeError,KeyError,AttributeError):
                report["erros"].append({"par":key,"pagina":page,"categoria":"registro_invalido"})
                continue
            if not candidate:continue
            control=candidate["numero_controle_pncp"]
            if control in known:metric(report,"duplicado_no_ciclo");continue
            report["candidatos"]+=1
            reason=classificar_radar(candidate["objeto"])[2]
            if reason.startswith("revisao_humana:"):
                report.setdefault("revisao_humana",[]).append({"controle":control,"motivo":reason})
            try:
                outcome=store.save(candidate)
                known.add(control)
                if outcome=="existente":report["existentes"]+=1
                elif outcome=="conflito_identidade":
                    report["conflitos_identidade"].append(control)
                    report["erros"].append({"controle":control,"categoria":outcome})
                else:
                    report["novos"]+=1
                    if outcome=="novo":report["alertas_fila_confirmados"]+=1
                    else:
                        pending.add(control)
                        state["alertas_pendentes"]=sorted(pending);save_state(state)
                        report["alertas_pendentes"].append(control)
                        report["erros"].append({"controle":control,"categoria":"alerta_pendente"})
            except (NetworkFailure,HTTPFailure,ValueError,KeyError,TypeError) as exc:
                # Não perder candidato quando banco falha: manter página e suspender escrita.
                report["erros"].append({"controle":control,"categoria":"persistencia","tipo":type(exc).__name__})
                complete=False;stopped=True;break
        if complete:
            cursor[key]=1 if not rows or page>=total else page+1
            stat["proxima_pagina"]=cursor[key]
        else:stat["estado"]="parcial_persistencia"
        save_state(state)
    if not stopped:
        for k in ("ate","retomar","consecutivos"):state.pop(k,None)
    report["estado"]="parcial" if report["erros"] else "execucao_ok_cobertura_incremental"
    # Orçamento/adiamento explícito sem mascarar falha real.
    if any(x["estado"]=="adiado" for x in report["consultas"]) and not report["erros"]:
        report["estado"]="parcial";report["erros"].append({"categoria":"orcamento_tempo"})
    state["ultimo_estado"]=report["estado"];save_state(state)
    return 2 if report["erros"] else 0

def main():
    # Cache contém apenas cursor e horários; relatório não inclui segredo.
    path=Path("data/pncp_cloud_state.json");rep=Path("data/pncp_cloud_report.json")
    report={"executado_em":dt.datetime.now(TZ).isoformat(),"estado":"falha"}
    try:
        state=validate_state(json.loads(path.read_text())) if path.exists() else {}
        t=Transport()
        store=Store(t,os.environ.get("SUPABASE_URL",""),os.environ.get("SUPABASE_KEY",""))
        rc=collect(t,store,state,report,lambda:dt.datetime.now(TZ),save_state=lambda x:atomic(path,x),automatic=os.environ.get("GITHUB_EVENT_NAME")=="schedule")
    except Exception as exc:
        # Falha explícita e sanitizada; não expor corpo HTTP ou chave.
        report.update(estado="falha",erros=[{"categoria":type(exc).__name__}]);rc=2
    atomic(rep,report)
    summary={k:v for k,v in report.items() if k!="pendencias_prazo_ti"}
    print(json.dumps(summary,ensure_ascii=False))
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"],"a") as f:
            f.write("## Radar PNCP — "+report["estado"]+"\n")
            f.write(f"Novos: {report.get('novos',0)} | existentes: {report.get('existentes',0)} | falhas: {len(report.get('erros',[]))}\n")
            f.write("Coleta limitada por página; não equivale a cobertura integral. Consulte o relatório.\n")
    if report["estado"].startswith("adiado"):print("::warning::Rodada adiada explicitamente; nenhuma cobertura nova declarada.")
    return rc
if __name__=="__main__":raise SystemExit(main())
