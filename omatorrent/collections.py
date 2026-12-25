"""Acervos brasileiros de uso livre no Internet Archive e feeds de rádios públicas.

Os filmes são escolhidos um a um: obras audiovisuais caem em domínio público no Brasil 70 anos
após a divulgação (Lei 9.610/98, art. 44), e a lista para em 1950. A busca livre por "cinema
brasileiro" não serviria: devolve envios sem licença e material adulto.
"""

FILMS = """
OsculosDoVovvFranciscoSantos1913Comodia_201707 RituaisEFestasBorroLuizThomazReis1916
NoPaizDasAmazonasJoaquimGonalvesDeAraajoESilvinoSantos1922Documentnrio CanoDaPrimaveraIginoBonfioli1923
SegredoDoCorcundaOAlbertoTraversa1924 AitarDaPraiaGentilRoiz1925Drama VenezaAmericanaUgoFalangola1925
ViagensDeCornlioPires1925 TesouroPerdidoHumbertoMauro1927 BrasaDormidaHumbertoMauro1928DramaAcao
FragmentosDaVidaJosMedina1929 SangueMineiroHumbertoMauro1929Drama
SaoPauloASinfoniaDaMetropoleRudolfRexLustigEAdalbertoKemeny1929Documentario JornalCarioca19301935
LbiosSemBeijosAdhemarGonzaga1930Drama UmPasseioCidadeDeTefiloOttoniNelliFilms1930
LimiteMrioPeixoto1931RioDeJaneiroDrama MulherOctavioGabusMendes1931 AoRedorDoBrasilLuizThomazReis1932
GangaBrutaHumbertoMauro1933Drama aloalocarnavaladhemargonzaga1936 LampioOReiDoCangao1936BenjaminAbraho
ODescobrimentoDoBrasilHumbertoMauro1937 AruanLLberoLuxardo1938AAoDrama TererNoResolveLuizDeBarros1938
OndeEstasFelicidadeMesquitinha1939Drama ArgilaHumbertoMauro1940Drama BandeirantesHumbertoMauro1940Ao
DespertarDaRedentoraOHumbertoMauro1942 BerlimNaBatucadaLuizDeBarros1944 ObrioGildaAbreu1946Drama
JudasEmSbadoDeAleluiaOHumbertoMauro1947 CarnavalNoFogoWatsonMacedo1949 vendavalmaravilhosoleitaodebarros1949
loucospormusicaadhemargonzaga1950
""".split()

COLLECTIONS = {
    "cinema": ("Cinema brasileiro clássico", "De 1913 a 1950, em domínio público: Limite, Ganga Bruta, O Ébrio",
               "identifier:(" + " OR ".join(FILMS) + ")"),
    "audiolivros": ("Audiolivros em português", "LibriVox, lidos por voluntários: Machado de Assis, Camões, Alencar",
                    "collection:librivoxaudio AND language:(por OR Portuguese)"),
    "colonial": ("Acervo da Música Brasileira", "Música colonial restaurada e gravada pelo projeto homônimo",
                 "mediatype:audio AND collection:acervo-da-musica-brasileira"),
    "netlabels": ("Selos independentes", "Música brasileira lançada com licença Creative Commons",
                  "collection:netlabels AND subject:(brasil OR brazil OR brazilian) AND licenseurl:*creativecommons*"),
}

# Feeds oficiais de rádios públicas e universitárias, com o áudio completo de cada episódio.
SENADO = "https://www12.senado.leg.br/radio/1/%s/podcast.xml"
FEEDS = [SENADO % x for x in (
    "autores-e-livros", "curta-musical", "capitulo-rock", "reportagem-especial", "radio-senado-entrevista", "sustentabilismo",
    "audiobook-arquivo-s-2013-o-senado-na-historia-do-brasil-1",
    "audiobook-arquivo-s-2013-o-senado-na-historia-do-brasil-volumes-6-a-10",
    "decantando-a-independencia-2013-dialogos-em-prosa-verso-e-melodia", "itinerarios-da-independencia",
    "senado-200-anos-a-historia-passa-por-aqui")] + [
    "https://jornal.usp.br/feed/podcast", "https://jornal.usp.br/editorias/radio-usp/feed/", "https://podcast.unesp.br/rss"]
