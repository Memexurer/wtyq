# wtyq

Prosta biblioteka ułatwiająca skryptowanie interakcji ze zdalnymi maszynami. 

## Co potrafi wtyq?

- Kopiowanie plików i katalogów między hostami: `await src.files.file(...).copy_to(dst.files.file(...))`. To samo API obsługuje pliki lokalne oraz SSH, SFTP, FTP i FTPS
- Otwieranie powłoki z terminalem PTY na hoście lub w wybranym kontekście: `await host.interactive("bash")`
- Zdalne wykonywanie poleceń i składanie potoków w stylu [Plumbum](https://plumbum.readthedocs.io/): `await (host["ps"]["-ef"] | host["wc"]["-l"]).run()`
- Zagnieżdżanie kontekstów wykonania, np. SSH -> sudo -> kontener: `host.context(Sudo(), LxcAttach("test-runner"))`. 
- wtyq.mysql: parametryzowane kwerendy, np. `await Mysql(host, database="db").query("SELECT * FROM users WHERE id = ?", user_id)`
- wtyq.mysql: tworzenie i import zrzutów SQL
- wtyq.cms: zapis i odczyt konfiguracji baz danych w WordPressie, Joomli i ConcreteCMS

## Motywacja

Niektóre skrypty po prostu są zbyt skomplikowane, żeby dało sie je dobrze i ładnie zrobić w czystym bashu. W folderze examples można właśnie znaleźć przykładowe skrypty dla których ta biblioteka została stworzona. 

## Dlaczego projekt korzysta z agenta?

Mechanizmy takie jak otwieranie powłoki czy rekurencyjne kopiowanie plików byłyby zbyt trudne do zaimplementowania w oparciu o same SSH. `wtyq` łączy się z serwerem po SSH, uploaduje binarkę agenta oraz tworzy połączenie po forwardowanym socketcie, przez którego później wysyła komendy.