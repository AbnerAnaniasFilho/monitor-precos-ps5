"""Interface comum dos coletores.

O pipeline só conhece esta interface: para adicionar uma loja, basta criar uma
classe que herde de Collector e implemente collect().
"""

from abc import ABC, abstractmethod

from monitor_ps5.models import Offer


class ParseError(Exception):
    """A página chegou, mas não tem o formato esperado: provavelmente a loja mudou o site."""


class Collector(ABC):
    """Coletor de uma loja.

    Parecido com uma interface em Java: a classe abstrata define o contrato e
    o Python impede criar um coletor que não implemente collect().
    """

    name: str  # identificador da loja, o mesmo usado em Offer.store

    @abstractmethod
    def collect(self) -> list[Offer]:
        """Busca as ofertas atuais da loja.

        Levanta FetchError (do http_client) se a loja não puder ser acessada,
        ou ParseError se a página vier num formato inesperado.
        """
