import ast
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from pncp_fila import ConsultaFalhou, execute_round, retry_after_seconds


class TestFila(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "queue.json"
        self.now = 1000
        self.queries = [("a", 8, "Dispensa"), ("b", 8, "Dispensa"), ("a", 6, "Pregão")]

    def run_round(self, search, process):
        return execute_round(self.path, self.queries, search, process,
                             clock=lambda: self.now, sleep=lambda _: None)

    def test_partial_resume_distinct_modality_and_dedup(self):
        def initial(t, m):
            if (t, m) == ("b", 8):
                raise ConsultaFalhou("rede")
            return [{"numeroControlePNCP": "unique"}]
        search, process = Mock(side_effect=initial), Mock()
        first = self.run_round(search, process)
        self.assertEqual((first["ok"], first["pendentes"]), (2, 1))
        self.assertEqual(search.call_count, 3)
        self.assertEqual(process.call_count, 1)
        state = json.loads(self.path.read_text())
        self.assertEqual(state["queries"][1]["attempts"], 1)
        retry = Mock(return_value=[{"numeroControlePNCP": "unique"}, {"numeroControlePNCP": "new"}])
        too_early = self.run_round(retry, process)
        self.assertEqual(too_early["ok"], 2)
        retry.assert_not_called()
        self.now += 3600
        second = self.run_round(retry, process)
        retry.assert_called_once_with("b", 8)
        self.assertEqual((second["ok"], second["pendentes"]), (3, 0))
        self.assertEqual(process.call_count, 3)
        # Após o intervalo normal, todos os pares podem ser consultados novamente.
        self.now += 3600
        empty = Mock(return_value=[])
        self.assertEqual(self.run_round(empty, process)["ok"], 3)
        self.assertEqual(empty.call_count, 3)

    def test_rate_limit_persisted_global(self):
        search = Mock(side_effect=ConsultaFalhou("HTTP 429", rate_limit=True, retry_after=7200))
        self.assertTrue(self.run_round(search, Mock())["rate_limited"])
        self.assertEqual(search.call_count, 1)
        self.now += 3600
        search.reset_mock()
        result = self.run_round(search, Mock())
        search.assert_not_called()
        self.assertEqual(result["pendentes"], 3)
        self.now += 3600
        search = Mock(return_value=[])
        self.assertEqual(self.run_round(search, Mock())["ok"], 3)

    def test_processing_exception_preserves_pending_and_delivered(self):
        search = Mock(return_value=[{"numeroControlePNCP": "done"}, {"numeroControlePNCP": "pending"}])
        self.queries = [self.queries[0]]
        process = Mock(side_effect=[None, RuntimeError("db")])
        self.assertEqual(self.run_round(search, process)["pendentes"], 1)
        self.now += 3600
        process = Mock()
        self.assertEqual(self.run_round(search, process)["pendentes"], 0)
        process.assert_called_once_with({"numeroControlePNCP": "pending"}, "a", "Dispensa")

    def test_backoff_bound_and_no_repeat_same_execution(self):
        self.queries = [self.queries[0]]
        for i in range(12):
            search = Mock(side_effect=ConsultaFalhou("rede"))
            self.assertEqual(self.run_round(search, Mock())["pendentes"], 1)
            search.assert_called_once()
            state = json.loads(self.path.read_text())
            self.assertLessEqual(state["queries"][0]["next_at"] - self.now, 3600)
            self.now += 3600

    def test_persistent_failure_24h_does_not_starve_healthy(self):
        self.queries = [(f"q{i}", 8, "Dispensa") for i in range(18)]
        calls = []
        def search(t, m):
            calls.append((self.now, t))
            if t == "q0":
                raise ConsultaFalhou("Rede sempre falha")
            return [{"numeroControlePNCP": t, "version": self.now}]
        process = Mock()
        for i in range(25):
            before = len(calls)
            result = self.run_round(search, process)
            self.assertEqual((result["ok"], result["pendentes"]), (17, 1))
            self.assertLessEqual(len(calls) - before, 18)
            self.now += 3600
        for t, _, _ in self.queries[1:]:
            times = [time for time, name in calls if name == t]
            self.assertGreaterEqual(len(times), 9)
            self.assertLessEqual(max(b-a for a,b in zip(times, times[1:])), 10800)
        self.assertEqual(sum(1 for _, t in calls if t == "q0"), 25)

    def test_future_search_updates_same_id(self):
        self.queries = [self.queries[0]]
        process = Mock()
        self.run_round(Mock(return_value=[{"numeroControlePNCP": "id", "price": 1}]), process)
        self.now += 3600
        self.run_round(Mock(return_value=[{"numeroControlePNCP": "id", "price": 2}]), process)
        self.assertEqual(process.call_count, 2)
        self.assertEqual(process.call_args.args[0]["price"], 2)

    def test_rate_limit_stale_healthy_not_reported_ok(self):
        self.queries = [self.queries[0], self.queries[1]]
        self.run_round(Mock(return_value=[]), Mock())
        self.now += 3600
        self.run_round(Mock(side_effect=ConsultaFalhou("429", rate_limit=True, retry_after=14400)), Mock())
        self.now += 10800
        search = Mock()
        result = self.run_round(search, Mock())
        self.assertEqual(result["pendentes"], 2)
        search.assert_not_called()

    def test_retry_after_seconds_and_http_date(self):
        self.assertEqual(retry_after_seconds("90", 1000), 90)
        self.assertEqual(retry_after_seconds("Thu, 01 Jan 1970 00:20:00 GMT", 1000), 200)
        self.assertEqual(retry_after_seconds("bad", 1000), 0)

    def test_corrupted_file_not_overwritten(self):
        self.path.write_text("bad")
        search = Mock()
        with self.assertRaises(json.JSONDecodeError):
            self.run_round(search, Mock())
        self.assertEqual(self.path.read_text(), "bad")
        search.assert_not_called()


class TestHTTP(unittest.TestCase):
    def setUp(self):
        # Carrega apenas função da fonte real, sem iniciar conexões de módulos.
        tree = ast.parse(Path("buscador_pncp.py").read_text())
        node = next(n for n in tree.body if isinstance(n, ast.FunctionDef)
                    and n.name == "buscar_contratacoes_pncp")
        self.get = Mock()
        self.request_exception = type("TestRequestException", (Exception,), {})
        env = dict(requests=SimpleNamespace(get=self.get, RequestException=self.request_exception),
                   HEADERS_PNCP={}, ConsultaFalhou=ConsultaFalhou, retry_after_seconds=retry_after_seconds)
        exec(compile(ast.Module(body=[node], type_ignores=[]), "buscador_pncp.py", "exec"), env)
        self.search = env["buscar_contratacoes_pncp"]

    def test_empty_is_success(self):
        self.get.return_value = SimpleNamespace(status_code=200, json=lambda: {"items": []})
        self.assertEqual(self.search("teste", 8), [])
        self.get.assert_called_once()

    def test_429(self):
        self.get.return_value = SimpleNamespace(status_code=429, headers={"Retry-After": "1800"})
        with self.assertRaises(ConsultaFalhou) as cm:
            self.search("teste", 8)
        self.assertTrue(cm.exception.rate_limit)
        self.assertEqual(cm.exception.retry_after, 1800)
        self.get.assert_called_once()

    def test_network_error(self):
        self.get.side_effect = self.request_exception("closed")
        with self.assertRaises(ConsultaFalhou):
            self.search("teste", 8)
        self.get.assert_called_once()

    def test_malformed_payload(self):
        self.get.return_value = SimpleNamespace(status_code=200, json=lambda: {"unexpected": []})
        with self.assertRaises(ConsultaFalhou):
            self.search("teste", 8)


if __name__ == "__main__":
    unittest.main()
