"""Horloge simulée des tests de pannes (story 7.10, AR-67 (5)) : une boucle asyncio dont le temps avance SEUL quand elle n'attend que des minuteries.

Un délai de 15 s ou de 20 s (`asyncio.timeout`, `asyncio.wait_for`, `asyncio.sleep`) est franchi instantanément ; tant qu'une vraie entrée-sortie (base
Postgres de test) est en attente, le temps réel s'écoule normalement (sans quoi un délai se déclencherait avant la réponse de la base). Aucune attente réelle
de 5, 10, 15, 20 ou 30 secondes : le temps simulé avancé est cumulé dans `boucle.avance` pour que les tests le vérifient.
"""

import asyncio
import selectors
import time


class _SelecteurVirtuel:
    """Enveloppe du sélecteur de la boucle : délègue tout, sauf `select` qui avance l'horloge au lieu d'attendre quand seules des minuteries restent."""

    def __init__(self, reel: selectors.BaseSelector, boucle: "BoucleVirtuelle") -> None:
        self._reel, self._boucle = reel, boucle

    def __getattr__(self, nom: str):
        return getattr(self._reel, nom)

    def select(self, timeout: float | None = None):
        if timeout is None or timeout <= 0:
            return self._reel.select(timeout)
        if len(self._reel.get_map()) > 1 or self._boucle.en_vol:  # une entrée-sortie réelle ou un travail en fil d'exécution (résolution DNS) est attendu
            return self._reel.select(min(timeout, 0.01))
        pretes = self._reel.select(0.002)  # laisse 2 ms réelles à un réveil d'un autre fil (requête du client de test) avant de faire avancer l'horloge
        if pretes:
            return pretes
        self._boucle.avance += timeout
        return []


class BoucleVirtuelle(asyncio.SelectorEventLoop):
    def __init__(self) -> None:
        super().__init__()
        self.avance = 0.0  # secondes de temps simulé écoulées
        self.en_vol = 0  # travaux `run_in_executor` en cours (résolution DNS d'une connexion : le temps réel doit s'écouler)
        self._selector = _SelecteurVirtuel(self._selector, self)

    def time(self) -> float:
        return time.monotonic() + self.avance

    def run_in_executor(self, executor, func, *args):
        futur = super().run_in_executor(executor, func, *args)
        self.en_vol += 1
        futur.add_done_callback(lambda _futur: setattr(self, "en_vol", self.en_vol - 1))
        return futur
