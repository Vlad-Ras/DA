FROM mcr.microsoft.com/dotnet/sdk:8.0 AS build

WORKDIR /source

COPY modules/admin-security/src/AdminSecurity.csproj modules/admin-security/src/
COPY modules/admin-security/tests/AdminSecurity.Tests.csproj modules/admin-security/tests/

RUN dotnet restore modules/admin-security/tests/AdminSecurity.Tests.csproj

COPY modules/admin-security/src/ modules/admin-security/src/
COPY modules/admin-security/tests/ modules/admin-security/tests/

RUN dotnet publish modules/admin-security/src/AdminSecurity.csproj \
    --configuration Release \
    --output /app/publish \
    --no-restore

FROM build AS test

RUN dotnet test modules/admin-security/tests/AdminSecurity.Tests.csproj \
    --configuration Release \
    --no-restore

ENTRYPOINT ["dotnet", "test", "modules/admin-security/tests/AdminSecurity.Tests.csproj", "--configuration", "Release", "--no-build", "--no-restore"]
FROM mcr.microsoft.com/dotnet/aspnet:8.0 AS runtime

WORKDIR /app

COPY --from=build /app/publish/ ./
COPY modules/admin-security/docker/health /da/health
COPY modules/admin-security/docker/migrate /da/migrate

RUN chmod +x /da/health /da/migrate

ENV ASPNETCORE_URLS=http://+:8080

EXPOSE 8080

ENTRYPOINT ["dotnet", "AdminSecurity.dll"]
